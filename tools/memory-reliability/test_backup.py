import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from memory_backup import backup, restore, safe_rel
import memory_backup

@unittest.skipUnless(sys.platform.startswith('linux'),'Linux backup tools')
class BackupTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.source=self.root/'source'; self.target=self.root/'target'; self.state=self.root/'state'
        self.source.mkdir(); self.target.mkdir(); (self.source/'中文.md').write_text('正文末尾\n',encoding='utf-8'); (self.source/'.env').write_text('synthetic')
    def tearDown(self): self.tmp.cleanup()
    def make(self): return backup(self.source,self.target,self.state,'synthetic',synthetic=True)
    def test_restore_versions(self):
        first=self.make(); (self.source/'中文.md').write_text('新正文',encoding='utf-8'); second=self.make()
        self.assertNotEqual(first['snapshot'],second['snapshot']); self.assertEqual(first['excluded'],1)
        got=restore(Path(first['target']),self.root/'restore',first['manifest_sha256']); self.assertEqual(got['files'],1)
        self.assertEqual((self.root/'restore/中文.md').read_text(encoding='utf-8'),'正文末尾\n')
    def test_tamper(self):
        result=self.make(); snap=Path(result['target']); (snap/'files/中文.md').write_text('tampered')
        with self.assertRaises(RuntimeError): restore(snap,self.root/'restore',result['manifest_sha256'])
        self.assertFalse((self.root/'restore').exists())
    def test_manifest(self):
        result=self.make(); snap=Path(result['target']); (snap/'manifest.json').write_text('{}')
        with self.assertRaises(RuntimeError): restore(snap,self.root/'restore',result['manifest_sha256'])
    def test_symlink(self):
        (self.source/'alias').symlink_to(self.source/'中文.md')
        with self.assertRaises(RuntimeError): self.make()
    def test_path(self):
        for value in ('../secret','/absolute','a/../b','a\\b','a//b'):
            with self.assertRaises(ValueError): safe_rel(value)
    def test_incomplete(self):
        snap=self.root/'.partial-fake'; snap.mkdir()
        with self.assertRaises(RuntimeError): restore(snap,self.root/'restore','0'*64)
    def test_existing_restore(self):
        result=self.make(); out=self.root/'restore';out.mkdir()
        with self.assertRaises(FileExistsError): restore(Path(result['target']),out,result['manifest_sha256'])
    def test_source_drift(self):
        real_scan=memory_backup.scan
        calls=0
        def changed(root,copy_to=None):
            nonlocal calls
            result=real_scan(root,copy_to)
            calls+=1
            if calls==1: (root/'中文.md').write_text('concurrent revision',encoding='utf-8')
            return result
        with mock.patch.object(memory_backup,'scan',side_effect=changed),self.assertRaises(RuntimeError): self.make()
        self.assertFalse(list(self.target.glob('agentdock-memory-backups/synthetic/[!.]*')))
    def test_interrupted_write_keeps_old_version(self):
        prior=self.make()
        with mock.patch.object(memory_backup,'write_file',side_effect=OSError('synthetic ENOSPC')),self.assertRaises(OSError): self.make()
        self.assertTrue((Path(prior['target'])/'COMPLETE').is_file())
        self.assertEqual(len(list(self.target.glob('agentdock-memory-backups/synthetic/[!.]*'))),1)
    def test_missing_target(self):
        self.target.rmdir()
        with self.assertRaises(RuntimeError): self.make()
        self.assertFalse(self.target.exists())
    def test_unreadable_directory(self):
        prior=self.make(); bad=self.source/'unreadable'; bad.mkdir()
        real_scandir=memory_backup.os.scandir
        def denied(path):
            if Path(path)==bad: raise PermissionError('synthetic unreadable subtree')
            return real_scandir(path)
        with mock.patch.object(memory_backup.os,'scandir',side_effect=denied),self.assertRaises(PermissionError): self.make()
        self.assertTrue((Path(prior['target'])/'COMPLETE').is_file())
        self.assertEqual(len(list(self.target.glob('agentdock-memory-backups/synthetic/[!.]*'))),1)
    def test_unreadable_snapshot(self):
        result=self.make(); snapshot=Path(result['target']); real_scandir=memory_backup.os.scandir
        def denied(path):
            if Path(path)==snapshot/'files': raise OSError('synthetic read failure')
            return real_scandir(path)
        with mock.patch.object(memory_backup.os,'scandir',side_effect=denied),self.assertRaises(OSError): restore(snapshot,self.root/'restore',result['manifest_sha256'])
        self.assertFalse((self.root/'restore').exists())
    def test_mount_identity(self):
        policy=memory_backup.MountPolicy('example.com:/backup','nfs4',self.target,memory_backup.os.getuid())
        good={'filesystems':[{'source':'example.com:/backup','fstype':'nfs4','target':str(self.target),'options':'rw,hard'}]}
        with mock.patch.object(memory_backup.subprocess,'check_output',return_value=json.dumps(good)):
            self.assertEqual(memory_backup.mount(self.target,policy)['source'],policy.source)
        for changes in ({'source':'other.example.com:/backup'},{'fstype':'ext4'},{'target':str(self.root)},{'options':'rw,soft'}):
            data={'filesystems':[{**good['filesystems'][0],**changes}]}
            with mock.patch.object(memory_backup.subprocess,'check_output',return_value=json.dumps(data)), self.assertRaises(RuntimeError): memory_backup.mount(self.target,policy)
        with mock.patch.object(memory_backup.subprocess,'check_output',return_value='{"filesystems": []}'), self.assertRaises(RuntimeError): memory_backup.mount(self.target,policy)
    def test_overlap_same_device(self):
        with self.assertRaises(RuntimeError): memory_backup.ensure_roots(self.source,self.source,self.state)
        with self.assertRaises(RuntimeError): memory_backup.ensure_roots(self.source,self.target,self.state)
    def test_local_state_checks_actual_mount_not_parent(self):
        self.state.mkdir(mode=0o700)
        with mock.patch.object(memory_backup.subprocess,'check_output',return_value='{"filesystems":[{"fstype":"nfs4"}]}') as run:
            with self.assertRaises(RuntimeError): memory_backup.ensure_local_state(self.state)
            self.assertIn(str(self.state),run.call_args.args[0])
        with mock.patch.object(memory_backup.subprocess,'check_output',return_value='{"filesystems":[{"fstype":"ext4"}]}'):
            memory_backup.ensure_local_state(self.state)
    def test_lock_held(self):
        self.state.mkdir(mode=0o700)
        with (self.state/'backup.lock').open('w') as handle:
            memory_backup.fcntl.flock(handle,memory_backup.fcntl.LOCK_EX|memory_backup.fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError): self.make()
    def test_production_path_restore_rejected(self):
        result=self.make()
        with self.assertRaises(RuntimeError): restore(Path(result['target']),self.source/'new',result['manifest_sha256'])
    def test_cli_rejects_placeholder_or_relative_path(self):
        for value in ('relative','/path/to/backup','/some/<target>'):
            with self.assertRaises(memory_backup.argparse.ArgumentTypeError): memory_backup.absolute(value)

if __name__=='__main__': unittest.main()
