import os
import sys
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path
from history_db_backup import backup,restore,create_db,create_bundle,refs,git
import history_db_backup as companion
import memory_backup

@unittest.skipUnless(sys.platform.startswith('linux'),'Linux backup tools')
class HistoryDB(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.repo=self.root/'repo'; self.repo.mkdir(); self.target=self.root/'target'; self.target.mkdir(); self.state=self.root/'state'
        git(self.repo,'init','-b','main'); git(self.repo,'config','user.name','Synthetic'); git(self.repo,'config','user.email','test@example.invalid')
        (self.repo/'note.md').write_text('initial'); git(self.repo,'add','note.md'); git(self.repo,'commit','-m','first'); git(self.repo,'branch','other'); git(self.repo,'tag','v1')
        (self.repo/'note.md').write_text('stashed'); git(self.repo,'stash','push','-m','synthetic'); (self.repo/'note.md').write_text('dirty')
        dbdir=self.root/'source-db'; dbdir.mkdir(); self.db=dbdir/'source.db'; self.connection=sqlite3.connect(self.db); self.connection.execute('PRAGMA journal_mode=WAL'); self.connection.execute('CREATE TABLE events(id INTEGER PRIMARY KEY,value TEXT)'); self.connection.execute("INSERT INTO events(value) VALUES('initial')"); self.connection.commit()
    def tearDown(self): self.connection.close(); self.tmp.cleanup()
    def make(self): return backup(self.repo,self.db,self.target,self.state,None,synthetic=True)
    def test_bundle_and_wal_restore(self):
        index=self.repo/'.git/index'; before=index.stat(); result=self.make(); after=index.stat()
        self.assertEqual((before.st_ino,before.st_mtime_ns),(after.st_ino,after.st_mtime_ns))
        self.assertEqual((self.repo/'note.md').read_text(),'dirty')
        out=restore(Path(result['target']),self.root/'restore',result['manifest_sha256'],None)
        self.assertEqual(out['database_counts']['events'],1); self.assertIn('refs/stash',refs(self.root/'restore/repository.git')['refs'])
        self.assertEqual(refs(self.repo),refs(self.root/'restore/repository.git'))
    def test_concurrent_wal_writer(self):
        stopped=threading.Event()
        def writer():
            with sqlite3.connect(self.db,timeout=3) as con:
                while not stopped.is_set(): con.execute('INSERT INTO events(value) VALUES (?)',('writer',)); con.commit(); time.sleep(.002)
        thread=threading.Thread(target=writer); thread.start()
        try: result=create_db(self.db,self.root/'copy.db',None); self.assertGreaterEqual(result['counts']['events'],1)
        finally: stopped.set(); thread.join()
        self.assertFalse(Path(str(self.root/'copy.db')+'-wal').exists())
        self.assertEqual(sqlite3.connect(self.root/'copy.db').execute('PRAGMA journal_mode').fetchone()[0],'delete')
    def test_detached(self):
        git(self.repo,'checkout','--detach','HEAD'); result=self.make()
        restore(Path(result['target']),self.root/'detached',result['manifest_sha256'],None)
        self.assertIsNone(refs(self.root/'detached/repository.git')['symbolic_head'])
    def test_unborn(self):
        empty=self.root/'empty'; empty.mkdir(); git(empty,'init')
        with self.assertRaises(RuntimeError): create_bundle(empty,self.root/'bad.bundle')
    def test_shallow(self):
        shallow=self.root/'shallow'; subprocess.run(['git','clone','--depth','1',self.repo.as_uri(),str(shallow)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        with self.assertRaises(RuntimeError): create_bundle(shallow,self.root/'bad.bundle')
    def test_partial_clone(self):
        git(self.repo,'config','extensions.partialClone','origin')
        with self.assertRaises(RuntimeError): create_bundle(self.repo,self.root/'bad.bundle')
        self.assertFalse((self.root/'bad.bundle').exists())
    def test_linked_worktree_head(self):
        wt=self.root/'linked'; git(self.repo,'worktree','add','--detach',wt,'HEAD')
        (wt/'only.md').write_text('worktree-only'); git(wt,'add','only.md'); git(wt,'commit','-m','detached only')
        oid=git(wt,'rev-parse','HEAD'); result=self.make()
        restored=restore(Path(result['target']),self.root/'linked-restore',result['manifest_sha256'],None)
        self.assertEqual(restored['worktree_heads'],1)
        self.assertEqual(git(self.root/'linked-restore/repository.git','rev-parse','refs/backup-worktree-heads/linked'),oid)
    def test_corrupt_artifact_and_manifest(self):
        result=self.make(); snap=Path(result['target']); original=(snap/'memory.db').read_bytes(); (snap/'memory.db').write_bytes(original[:-1])
        with self.assertRaises(RuntimeError): restore(snap,self.root/'bad1',result['manifest_sha256'],None)
        self.assertFalse((self.root/'bad1').exists()); (snap/'memory.db').write_bytes(original)
        with self.assertRaises(RuntimeError): restore(snap,self.root/'bad2','0'*64,None)
        self.assertFalse((self.root/'bad2').exists())
    def test_missing_source_db(self):
        with self.assertRaises((OSError,sqlite3.Error)): create_db(self.root/'missing.db',self.root/'temp.db',None)
        self.assertFalse((self.root/'missing.db').exists())
    def test_schema_separation(self):
        result=self.make()
        with self.assertRaises(RuntimeError): memory_backup.restore(Path(result['target']),self.root/'wrong-schema',result['manifest_sha256'])
    def test_rename_retry_after_success(self):
        rename=companion.os.rename
        def succeeded_then_failed(source,destination):
            rename(source,destination); raise FileNotFoundError('synthetic NFS replay after successful rename')
        with mock.patch.object(companion.os,'rename',side_effect=succeeded_then_failed): result=self.make()
        self.assertTrue((Path(result['target'])/'COMPLETE').is_file())
        self.assertTrue((self.state/'history-db'/(result['snapshot']+'.json')).is_file())
    @unittest.skipUnless(os.environ.get('AGENTDOCK_TEST_SQLITE_EXTENSION'), 'optional test SQLite extension unavailable')
    def test_extension_restored_without_external_dependency(self):
        result=backup(self.repo,self.db,self.target,self.state,Path(os.environ['AGENTDOCK_TEST_SQLITE_EXTENSION']),synthetic=True)
        snap=Path(result['target']); self.assertTrue((snap/companion.EXTENSION_ARTIFACT).is_file())
        restored=restore(snap,self.root/'with-extension',result['manifest_sha256'],None)
        self.assertTrue(restored['stored_extension_used'])
    def test_invalid_extension(self):
        path=self.root/'unapproved.txt'; path.write_text('synthetic')
        with sqlite3.connect(':memory:') as conn,self.assertRaises(RuntimeError): companion.load_vec(conn,path)
    def test_restore_inside_db_parent_rejected(self):
        result=self.make()
        with self.assertRaises(RuntimeError): restore(Path(result['target']),self.db.parent/'new',result['manifest_sha256'],None)

if __name__=='__main__': unittest.main()
