#!/usr/bin/env python3
"""Companion immutable bundle + SQLite online backup; formal source is read-only."""
import argparse
from contextlib import closing
try:
    import fcntl
except ImportError:
    fcntl=None
import hashlib
import importlib.metadata
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from memory_backup import mount, owned_private, fsync_dir, write_file, absolute, mount_arguments, mount_policy, ensure_roots, ensure_local_state, new_restore_destination, publish_restored

ARTIFACTS={'history.bundle','memory.db'}
EXTENSION_ARTIFACT='vec0.so'

def now(): return datetime.now(timezone.utc).isoformat()
def file_hash(path):
    h=hashlib.sha256(); size=0
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as handle:
        before=os.fstat(handle.fileno())
        if not stat.S_ISREG(before.st_mode): raise RuntimeError('artifact is not regular')
        while chunk:=handle.read(1024*1024): h.update(chunk); size+=len(chunk)
        after=os.fstat(handle.fileno())
    if (before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns) or size!=before.st_size: raise RuntimeError('artifact changed while hashing')
    return {'sha256':h.hexdigest(),'size':size}

def git(repo,*args,ok=True):
    env=dict(os.environ,GIT_OPTIONAL_LOCKS='0')
    result=subprocess.run(['git','--no-optional-locks','-c','core.fsmonitor=false','-c','core.hooksPath=/dev/null','-C',str(repo),*map(str,args)],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=300,check=False)
    if ok and result.returncode: raise RuntimeError('git command failed: '+args[0])
    return result.stdout.decode('utf-8',errors='strict').strip() if ok else result

def refs(repo):
    head=git(repo,'rev-parse','--verify','HEAD')
    sym=git(repo,'symbolic-ref','-q','HEAD',ok=False)
    if sym.returncode not in (0,1): raise RuntimeError('HEAD lookup failed')
    refs_map={}
    for line in git(repo,'for-each-ref','--format=%(objectname) %(refname)').splitlines():
        oid,name=line.split(' ',1); refs_map[name]=oid
    return {'head':head,'symbolic_head':sym.stdout.decode().strip() or None,'refs':refs_map,'commits':int(git(repo,'rev-list','--all','--count')),'object_format':git(repo,'rev-parse','--show-object-format')}

def capture_git(repo):
    result=refs(repo)
    common=Path(git(repo,'rev-parse','--git-common-dir'))
    if not common.is_absolute(): common=repo/common
    heads={}
    worktrees=common/'worktrees'
    if worktrees.is_dir():
        for path in sorted(worktrees.iterdir()):
            if path.is_symlink() or not (path/'HEAD').is_file(): raise RuntimeError('unexpected linked worktree metadata')
            name='worktrees/'+path.name+'/HEAD'
            heads[name]=git(repo,'rev-parse','--verify',name)
    if any(name.startswith('refs/backup-worktree-heads/') for name in result['refs']): raise RuntimeError('backup worktree ref namespace already used')
    result['worktree_heads']=heads
    return result

def create_bundle(repo,path):
    if git(repo,'rev-parse','--is-shallow-repository')!='false': raise RuntimeError('shallow repository unsupported')
    gitdir=Path(git(repo,'rev-parse','--absolute-git-dir'))
    common=Path(git(repo,'rev-parse','--git-common-dir'))
    if not common.is_absolute(): common=repo/common
    if any((d/name).exists() for d in (gitdir,common) for name in ('objects/info/alternates','info/grafts')): raise RuntimeError('alternate/graft repository unsupported')
    partial=git(repo,'config','--get-regexp',r'^(extensions\.partialclone|remote\..*\.promisor)$',ok=False).returncode
    if partial!=1: raise RuntimeError('partial clone or unreadable Git config unsupported')
    before=capture_git(repo)
    # Explicit HEAD handles detached HEAD in addition to all reachable refs.
    git(repo,'bundle','create',path,'--all','HEAD')
    advertised={name:oid for oid,name in (line.split(' ',1) for line in git(repo,'bundle','list-heads',path).splitlines())}
    if advertised!={**before['refs'],**before['worktree_heads'],'HEAD':before['head']} or capture_git(repo)!=before: raise RuntimeError('Git reference drift or bundle coverage mismatch')
    git(repo,'bundle','verify',path)
    os.chmod(path,0o600)
    with path.open('rb') as handle: os.fsync(handle.fileno())
    return before

def load_vec(conn,extension):
    if extension is None: return
    if extension.is_symlink() or not extension.is_file() or extension.suffix!='.so': raise RuntimeError('explicit regular Linux SQLite extension required')
    conn.enable_load_extension(True)
    try: conn.load_extension(str(extension))
    finally: conn.enable_load_extension(False)

def uri(path,immutable=False): return path.resolve(strict=True).as_uri()+'?mode=ro'+('&immutable=1' if immutable else '')

def summarize_db(path,extension):
    with closing(sqlite3.connect(uri(path,True),uri=True)) as conn:
        load_vec(conn,extension)
        integrity=conn.execute('PRAGMA integrity_check').fetchall()
        if integrity!=[('ok',)]: raise RuntimeError('SQLite integrity check failed')
        tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        names=['project','entity','note_content','observation','relation','search_index','search_vector_chunks','events']
        counts={name:conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name in names if name in tables}
        projects=[]
        if 'project' in tables:
            cols={r[1] for r in conn.execute('PRAGMA table_info(project)')}
            if not {'name','path','external_id','is_default'}<=cols: raise RuntimeError('unexpected project schema')
            projects=[dict(zip(('name','path','external_id','is_default'),row)) for row in conn.execute('SELECT name,path,external_id,is_default FROM project ORDER BY name')]
        return {'integrity':'ok','foreign_key_violations':len(conn.execute('PRAGMA foreign_key_check').fetchall()),'schema_version':conn.execute('PRAGMA schema_version').fetchone()[0], 'page_count':conn.execute('PRAGMA page_count').fetchone()[0], 'counts':counts,'projects':projects}

def prove_live_db(path,service_unit):
    pid=int(subprocess.check_output(['systemctl','--user','show',service_unit,'-p','MainPID','--value'],text=True).strip())
    if pid<=0: raise RuntimeError('Basic Memory process is not running')
    expected=path.stat(); matches=False
    for fd in (Path('/proc')/str(pid)/'fd').iterdir():
        try: st=fd.stat()
        except OSError: continue
        if (st.st_dev,st.st_ino)==(expected.st_dev,expected.st_ino): matches=True; break
    if not matches: raise RuntimeError('source DB inode does not match live process')
    return pid

def database_provenance(path,pid,application_version):
    with closing(sqlite3.connect(uri(path),uri=True,timeout=5)) as conn:
        mode=conn.execute('PRAGMA journal_mode').fetchone()[0]
    flag=None
    if pid is not None:
        # Extract only the named policy flag; do not persist or display the process environment.
        key=b'BASIC_MEMORY_INDEX_WRITE_BACK_FRONTMATTER='
        for item in (Path('/proc')/str(pid)/'environ').read_bytes().split(b'\0'):
            if item.startswith(key):
                value=item[len(key):].decode('ascii').lower()
                flag=value if value in ('true','false','1','0') else 'unrecognized'
    return {'basic_memory_version':application_version if pid is not None else None,'source_database':str(path),'source_journal_mode':mode,'index_write_back_frontmatter':flag,'sqlite_backup_version':sqlite3.sqlite_version}

def create_db(source,dest,extension):
    deadline=time.monotonic()+240
    def progress(status,remaining,total):
        if time.monotonic()>deadline: raise TimeoutError('SQLite online backup exceeded deadline')
    before=source.stat()
    with closing(sqlite3.connect(uri(source),uri=True,timeout=5)) as src, closing(sqlite3.connect(dest,timeout=5)) as dst:
        src.execute('PRAGMA query_only=ON')
        src.backup(dst,pages=-1,progress=progress,sleep=0.1)
        load_vec(dst,extension)
        if dst.execute('PRAGMA journal_mode=DELETE').fetchone()[0].lower()!='delete': raise RuntimeError('snapshot journal normalization failed')
    after=source.stat()
    if (before.st_dev,before.st_ino)!=(after.st_dev,after.st_ino): raise RuntimeError('source DB replaced during backup')
    if any(Path(str(dest)+suffix).exists() for suffix in ('-wal','-shm','-journal')): raise RuntimeError('snapshot sidecar remains')
    os.chmod(dest,0o600)
    with dest.open('rb') as handle: os.fsync(handle.fileno())
    return summarize_db(dest,extension)

def copy_artifact(source,dest,expected):
    h=hashlib.sha256(); size=0
    fd=os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'wb') as out,source.open('rb') as inp:
        while chunk:=inp.read(1024*1024): out.write(chunk); h.update(chunk); size+=len(chunk)
        out.flush(); os.fsync(out.fileno())
    if {'sha256':h.hexdigest(),'size':size}!=expected or file_hash(dest)!=expected: raise RuntimeError('artifact copy mismatch')

def backup(repo,db,target,state,extension,synthetic=False,policy=None,service_unit=None,application_version=None):
    if fcntl is None: raise RuntimeError('Linux server required')
    if not synthetic:
        if policy is None or not service_unit or not application_version: raise RuntimeError('explicit mount and service provenance required')
        mount(target,policy); ensure_roots(repo,target,state); ensure_roots(db,target,state); pid=prove_live_db(db,service_unit)
    else: pid=None
    state.mkdir(parents=True,exist_ok=True,mode=0o700); owned_private(state)
    if not synthetic: ensure_local_state(state)
    lockfd=os.open(state/'backup.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    target_fd=os.open(target,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(lockfd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if not synthetic: mount(target,policy)
        st=os.fstat(target_fd); current=target.stat()
        if (st.st_dev,st.st_ino)!=(current.st_dev,current.st_ino): raise RuntimeError('target changed')
        namespace=Path(f'/proc/self/fd/{target_fd}')/'agentdock-memory-backups'; namespace.mkdir(mode=0o700,exist_ok=True)
        owner=None if synthetic else policy.owner_uid; owned_private(namespace,owner)
        folder=namespace/'history-db'; folder.mkdir(mode=0o700,exist_ok=True); owned_private(folder,owner)
        records=state/'history-db'; records.mkdir(mode=0o700,exist_ok=True); owned_private(records)
        snapshot=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]; started=now()
        if shutil.disk_usage(records).free < db.stat().st_size*2 + 16*1024*1024: raise RuntimeError('insufficient local staging space')
        with tempfile.TemporaryDirectory(prefix='capture-',dir=records) as temp:
            temp=Path(temp)
            history=create_bundle(repo,temp/'history.bundle'); git_finished=now()
            provenance=database_provenance(db,pid,application_version)
            expected_extension=file_hash(extension) if extension else None
            database=create_db(db,temp/'memory.db',extension); db_finished=now()
            if not synthetic and prove_live_db(db,service_unit)!=pid: raise RuntimeError('Basic Memory process changed during capture')
            artifacts={name:file_hash(temp/name) for name in sorted(ARTIFACTS)}
            extension_digest=None
            if extension:
                if file_hash(extension)!=expected_extension: raise RuntimeError('SQLite extension changed during capture')
                copy_artifact(extension,temp/EXTENSION_ARTIFACT,expected_extension)
                artifacts[EXTENSION_ARTIFACT]=expected_extension
                extension_digest=expected_extension['sha256']
            manifest={'schema':2,'kind':'git-history-basic-memory-db','snapshot':snapshot,'started_at':started,'git_finished_at':git_finished,'database_finished_at':db_finished,'git_source':str(repo),'git':history,'sqlite':database,'database_provenance':provenance,'artifacts':artifacts,'extension_sha256':extension_digest}
            raw=json.dumps(manifest,ensure_ascii=False,sort_keys=True,indent=2).encode(); digest=hashlib.sha256(raw).hexdigest()
            if shutil.disk_usage(folder).free < sum(x['size'] for x in artifacts.values())+16*1024*1024: raise RuntimeError('insufficient backup destination space')
            staging=folder/('.partial-'+snapshot); staging.mkdir(mode=0o700)
            for name,expected in artifacts.items(): copy_artifact(temp/name,staging/name,expected)
            write_file(staging/'manifest.json',raw); write_file(staging/'COMPLETE',digest.encode()); fsync_dir(staging)
            if not synthetic: mount(target,policy)
            final=folder/snapshot
            if final.exists(): raise RuntimeError('snapshot id collision')
            try: os.rename(staging,final)
            except OSError:
                if staging.exists() or not final.is_dir() or (final/'COMPLETE').read_text()!=digest or hashlib.sha256((final/'manifest.json').read_bytes()).hexdigest()!=digest: raise
            fsync_dir(folder); fsync_dir(namespace)
            result={'snapshot':snapshot,'manifest_sha256':digest,'target':str(target/'agentdock-memory-backups/history-db'/snapshot),'commits':history['commits'],'refs':len(history['refs']),'worktree_heads':len(history['worktree_heads']),'database_counts':database['counts'],'artifact_bytes':{k:v['size'] for k,v in artifacts.items()}}
            write_file(records/(snapshot+'.json'),json.dumps(result,sort_keys=True).encode()); fsync_dir(records)
            return result
    finally: os.close(target_fd); os.close(lockfd)

def restore(snapshot,destination,expected_digest,extension):
    if snapshot.name.startswith('.partial-') or snapshot.is_symlink(): raise RuntimeError('unsafe snapshot')
    files=list(snapshot.iterdir())
    if any(p.is_symlink() or not p.is_file() for p in files): raise RuntimeError('unexpected artifact type')
    raw=(snapshot/'manifest.json').read_bytes(); digest=hashlib.sha256(raw).hexdigest()
    if digest!=expected_digest or (snapshot/'COMPLETE').read_text()!=digest: raise RuntimeError('manifest mismatch')
    manifest=json.loads(raw)
    names=set(manifest['artifacts'])
    if manifest['schema']!=2 or manifest['kind']!='git-history-basic-memory-db' or manifest['snapshot']!=snapshot.name or names not in (ARTIFACTS,ARTIFACTS|{EXTENSION_ARTIFACT}) or {p.name for p in files}!=names|{'manifest.json','COMPLETE'}: raise RuntimeError('snapshot schema mismatch')
    protected=[]
    if manifest.get('git_source'): protected.append(Path(manifest['git_source']))
    source_db=manifest.get('database_provenance',{}).get('source_database')
    if source_db: protected.append(Path(source_db).parent)
    if any(destination.resolve().is_relative_to(p.resolve()) for p in protected): raise RuntimeError('restore into original source is forbidden')
    if EXTENSION_ARTIFACT in names:
        if manifest['extension_sha256']!=manifest['artifacts'][EXTENSION_ARTIFACT]['sha256']: raise RuntimeError('stored SQLite extension SHA mismatch')
    elif manifest['extension_sha256']!=(file_hash(extension)['sha256'] if extension else None): raise RuntimeError('external SQLite extension mismatch')
    for name,expected in manifest['artifacts'].items():
        if file_hash(snapshot/name)!=expected: raise RuntimeError('snapshot artifact mismatch')
    if destination.exists() or destination.is_symlink(): raise FileExistsError('restore destination exists')
    staging=new_restore_destination(destination)
    for name,expected in manifest['artifacts'].items(): copy_artifact(snapshot/name,staging/name,expected)
    history=manifest['git']; repo=staging/'repository.git'
    git(staging,'init','--bare','--object-format='+history['object_format'],repo)
    git(repo,'bundle','verify',staging/'history.bundle')
    git(repo,'bundle','unbundle',staging/'history.bundle')
    saved_refs=dict(history['refs'])
    for pseudo_ref,oid in history['worktree_heads'].items():
        if not pseudo_ref.startswith('worktrees/') or not pseudo_ref.endswith('/HEAD'): raise RuntimeError('invalid worktree head name')
        name='refs/backup-worktree-heads/'+pseudo_ref[len('worktrees/'):-len('/HEAD')]
        git(repo,'check-ref-format',name)
        if name in saved_refs: raise RuntimeError('worktree ref collision')
        saved_refs[name]=oid
    for name,oid in saved_refs.items():
        git(repo,'check-ref-format',name); git(repo,'update-ref',name,oid)
    if history['symbolic_head']: git(repo,'symbolic-ref','HEAD',history['symbolic_head'])
    else: git(repo,'update-ref','--no-deref','HEAD',history['head'])
    expected={k:v for k,v in history.items() if k!='worktree_heads'}; expected['refs']=saved_refs
    if refs(repo)!=expected: raise RuntimeError('restored Git references or reachable commits mismatch')
    git(repo,'fsck','--full')
    verified_extension=staging/EXTENSION_ARTIFACT if EXTENSION_ARTIFACT in names else extension
    database=summarize_db(staging/'memory.db',verified_extension)
    if database!=manifest['sqlite']: raise RuntimeError('restored database metadata mismatch')
    if file_hash(staging/'memory.db')!=manifest['artifacts']['memory.db']: raise RuntimeError('restored database changed')
    publish_restored(staging,destination)
    return {'result':'PASS','snapshot':manifest['snapshot'],'manifest_sha256':digest,'commits':history['commits'],'refs':len(history['refs']),'worktree_heads':len(history['worktree_heads']),'database_counts':database['counts'],'foreign_key_violations':database['foreign_key_violations'],'stored_extension_used':EXTENSION_ARTIFACT in names,'destination':str(destination)}

def main():
    parser=argparse.ArgumentParser(); sub=parser.add_subparsers(dest='command',required=True)
    b=sub.add_parser('backup'); b.add_argument('--repo',type=absolute,required=True); b.add_argument('--database',type=absolute,required=True); b.add_argument('--state',type=absolute,required=True); b.add_argument('--service-unit',required=True); b.add_argument('--application-version',required=True); b.add_argument('--sqlite-extension',type=absolute); mount_arguments(b)
    r=sub.add_parser('restore'); r.add_argument('--snapshot',type=absolute,required=True); r.add_argument('--destination',type=absolute,required=True); r.add_argument('--manifest-sha256',required=True); r.add_argument('--sqlite-extension',type=absolute); mount_arguments(r)
    args=parser.parse_args(); policy=mount_policy(args)
    if args.command=='backup': result=backup(args.repo,args.database,args.target,args.state,args.sqlite_extension,policy=policy,service_unit=args.service_unit,application_version=args.application_version)
    else:
        mount(args.target,policy)
        if not args.snapshot.resolve(strict=True).is_relative_to((args.target/'agentdock-memory-backups/history-db').resolve(strict=True)) or args.destination.resolve().is_relative_to(args.target.resolve()): raise RuntimeError('unapproved restore path')
        result=restore(args.snapshot,args.destination,args.manifest_sha256,args.sqlite_extension)
    print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__': main()
