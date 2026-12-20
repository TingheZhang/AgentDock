#!/usr/bin/env python3
"""Immutable file snapshots of formal memory. No writes to source or Git."""
import argparse
from dataclasses import dataclass
import contextlib
try:
    import fcntl
except ImportError:
    fcntl=None
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

EXCLUDED_DIRS = {'.git','.basic-memory','__pycache__'}
SECRET_NAMES = {'.env','.credentials.yaml','.credentials.json','credentials.json','credentials.yaml','id_rsa','id_ed25519'}
SECRET_PATTERN = re.compile(rb'(?:sk-[A-Za-z0-9_-]{20,}|-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----)')

class SourceDrift(RuntimeError): pass

def raise_walk_error(error): raise error

def sha(raw): return hashlib.sha256(raw).hexdigest()
def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)

@dataclass(frozen=True)
class MountPolicy:
    source: str
    fstype: str
    mountpoint: Path
    owner_uid: int

def absolute(value):
    path=Path(value)
    if not path.is_absolute() or str(path).startswith('/path/to/') or '<' in str(path) or '>' in str(path):
        raise argparse.ArgumentTypeError('explicit absolute non-placeholder path required')
    return path

def mount(path, policy):
    result=json.loads(subprocess.check_output(['findmnt','-J','-T',str(path),'-o','SOURCE,FSTYPE,TARGET,OPTIONS'],text=True))
    entries=result.get('filesystems') or []
    if len(entries)!=1: raise RuntimeError('mount identity unavailable')
    data=entries[0]
    if data['source']!=policy.source or data['fstype']!=policy.fstype or Path(data['target'])!=policy.mountpoint:
        raise RuntimeError('approved mount unavailable')
    if data['fstype'] in ('nfs','nfs4') and 'hard' not in data['options'].split(','):
        raise RuntimeError('approved NFS must use hard mount')
    return data

def ensure_roots(source,target,state):
    source=source.resolve(strict=True); target=target.resolve(strict=True); state=state.resolve()
    if source.is_relative_to(target) or target.is_relative_to(source) or state.is_relative_to(source) or state.is_relative_to(target):
        raise RuntimeError('source, backup target and local state must be separate')
    if source.stat().st_dev==target.stat().st_dev: raise RuntimeError('source and target share device')
    if not state.parent.is_dir(): raise RuntimeError('local state parent must exist')
    ensure_local_state(state if state.exists() else state.parent)

def ensure_local_state(path):
    mounted=json.loads(subprocess.check_output(['findmnt','-J','-T',str(path),'-o','FSTYPE'],text=True)).get('filesystems') or []
    if len(mounted)!=1: raise RuntimeError('local state mount identity unavailable')
    fs=mounted[0]['fstype']
    if fs in ('nfs','nfs4','cifs','smb3','9p','ceph','glusterfs') or fs.startswith('fuse.'):
        raise RuntimeError('backup lock/state must be on local storage')

def mount_arguments(parser):
    parser.add_argument('--target',type=absolute,required=True)
    parser.add_argument('--mount-source',required=True)
    parser.add_argument('--mount-fstype',required=True)
    parser.add_argument('--mountpoint',type=absolute,required=True)
    parser.add_argument('--target-owner-uid',type=int)

def mount_policy(args):
    if fcntl is None: raise RuntimeError('Linux server required for backup and restore')
    owner=os.getuid() if args.target_owner_uid is None else args.target_owner_uid
    if not args.mount_source or '<' in args.mount_source or '>' in args.mount_source or not args.mount_fstype or owner<0:
        raise RuntimeError('invalid mount policy')
    return MountPolicy(args.mount_source,args.mount_fstype,args.mountpoint,owner)

def new_restore_destination(destination):
    if destination.exists() or destination.is_symlink() or not destination.parent.is_dir(): raise RuntimeError('fresh destination under existing parent required')
    return Path(tempfile.mkdtemp(prefix='.restore-partial-',dir=destination.parent))

def publish_restored(staging,destination):
    destination.mkdir(mode=0o700,exist_ok=False)
    os.replace(staging,destination)
    fsync_dir(destination.parent)

def owned_private(path, expected_owner=None):
    st=path.stat(follow_symlinks=False)
    owner=os.getuid() if expected_owner is None else expected_owner
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != owner or st.st_mode & 0o077 or not os.access(path,os.R_OK|os.W_OK|os.X_OK):
        raise RuntimeError('backup directory is not private and owned by executor')

def safe_rel(name):
    path=PurePosixPath(name)
    if path.is_absolute() or not path.parts or '..' in path.parts or '\\' in name or path.as_posix()!=name:
        raise ValueError('invalid manifest path')
    return Path(*path.parts)

def file_record(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as handle:
        before=os.fstat(handle.fileno())
        if not stat.S_ISREG(before.st_mode): raise RuntimeError('nonregular source file')
        raw=handle.read(); after=os.fstat(handle.fileno())
    fp=lambda st:(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns,stat.S_IMODE(st.st_mode))
    if fp(before)!=fp(after) or fp(after)!=fp(path.stat(follow_symlinks=False)) or len(raw)!=before.st_size:
        raise SourceDrift('file changed while reading')
    return raw,{'size':len(raw),'sha256':sha(raw),'mode':stat.S_IMODE(before.st_mode)},list(fp(before))

def scan(root,copy_to=None):
    included={}; excluded={}; fingerprints={}; secret_hits=0
    for current,dirs,files in os.walk(root,followlinks=False,onerror=raise_walk_error):
        directory=Path(current)
        for name in sorted(dirs[:]):
            path=directory/name; rel=path.relative_to(root).as_posix()
            if path.is_symlink(): raise RuntimeError('source symlink requires explicit resolution')
            if name in EXCLUDED_DIRS:
                excluded[rel]='directory metadata/runtime'; dirs.remove(name)
        for name in sorted(files):
            path=directory/name; rel=path.relative_to(root).as_posix()
            if path.is_symlink(): raise RuntimeError('source symlink requires explicit resolution')
            if name in SECRET_NAMES or name.startswith('.env.') or name.endswith(('.stage','.tmp','.db-wal','.db-shm')) or name in ('.git','index.db','knowledge.db','memory.db'):
                excluded[rel]='credential/runtime/temporary path'; continue
            raw, record, fingerprint=file_record(path)
            included[rel]=record; fingerprints[rel]=fingerprint
            if SECRET_PATTERN.search(raw): secret_hits+=1
            if copy_to is not None:
                output=copy_to/safe_rel(rel); output.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
                write_file(output,raw,0o600)
    return included,excluded,fingerprints,secret_hits

def write_file(path,raw,mode=0o600):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode)
    with os.fdopen(fd,'wb') as handle:
        handle.write(raw); handle.flush(); os.fsync(handle.fileno())

def sync_tree(path):
    for directory,_,_ in os.walk(path,topdown=False,onerror=raise_walk_error): fsync_dir(directory)

def verify_payload(payload,entries):
    actual={}
    for current,dirs,files in os.walk(payload,followlinks=False,onerror=raise_walk_error):
        for name in dirs+files:
            path=Path(current)/name
            if path.is_symlink(): raise RuntimeError('snapshot symlink')
        for name in files:
            path=Path(current)/name; raw,record,_=file_record(path)
            actual[path.relative_to(payload).as_posix()]={'size':len(raw),'sha256':record['sha256']}
    expected={name:{'size':record['size'],'sha256':record['sha256']} for name,record in entries.items()}
    if actual!=expected: raise RuntimeError('snapshot payload mismatch')

def backup(source,target,state,scope,synthetic=False,policy=None):
    if fcntl is None: raise RuntimeError('Linux server required')
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}',scope): raise RuntimeError('invalid snapshot scope')
    if not source.is_dir() or source.is_symlink() or not target.is_dir() or target.is_symlink(): raise RuntimeError('source/target missing or symlink')
    if not synthetic:
        if policy is None: raise RuntimeError('mount policy required')
        mount(target,policy); ensure_roots(source,target,state)
    state.mkdir(parents=True,exist_ok=True,mode=0o700); owned_private(state)
    if not synthetic: ensure_local_state(state)
    lockfd=os.open(state/'backup.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    target_fd=os.open(target,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(lockfd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        # All destination traversal anchored on the verified opened NFS directory.
        anchored=Path(f'/proc/self/fd/{target_fd}')
        if not synthetic: mount(target,policy)
        if os.fstat(target_fd).st_dev!=target.stat().st_dev or os.fstat(target_fd).st_ino!=target.stat().st_ino: raise RuntimeError('target changed')
        # A numeric mapped owner is supplied explicitly for the verified mount.
        nfs_owner=None if synthetic else policy.owner_uid
        namespace=anchored/'agentdock-memory-backups'
        namespace.mkdir(mode=0o700,exist_ok=True); owned_private(namespace,nfs_owner)
        folder=namespace/scope; folder.mkdir(mode=0o700,exist_ok=True); owned_private(folder,nfs_owner)
        snapshot=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]
        staging=folder/('.partial-'+snapshot); staging.mkdir(mode=0o700)
        payload=staging/'files'; payload.mkdir(mode=0o700)
        before,excluded,fp,hits=scan(source)
        required=sum(x['size'] for x in before.values())
        if shutil.disk_usage(folder).free < required + 16*1024*1024: raise RuntimeError('insufficient free space')
        captured,excluded2,fp2,hits2=scan(source,payload)
        after,excluded3,fp3,hits3=scan(source)
        if (before,excluded,fp,hits)!=(captured,excluded2,fp2,hits2) or (before,excluded,fp,hits)!=(after,excluded3,fp3,hits3): raise SourceDrift('source drift; incomplete snapshot retained')
        verify_payload(payload,before)
        manifest={'schema':1,'snapshot':snapshot,'scope':scope,'source':str(source),'files':before,'excluded':excluded,'secret_pattern_file_count':hits,'bytes':sum(x['size'] for x in before.values())}
        raw=json.dumps(manifest,ensure_ascii=False,sort_keys=True,indent=2).encode('utf-8')
        write_file(staging/'manifest.json',raw); write_file(staging/'COMPLETE',sha(raw).encode('ascii'))
        sync_tree(staging)
        if not synthetic: mount(target,policy)
        final=folder/snapshot; os.rename(staging,final); fsync_dir(folder); fsync_dir(namespace)
        external={'snapshot':snapshot,'scope':scope,'manifest_sha256':sha(raw),'included':len(before),'excluded':len(excluded),'bytes':manifest['bytes'],'secret_pattern_file_count':hits,'target':str(target/'agentdock-memory-backups'/scope/snapshot)}
        write_file(state/(snapshot+'.json'),json.dumps(external,sort_keys=True).encode()); fsync_dir(state)
        return external
    finally:
        os.close(target_fd); os.close(lockfd)

def restore(snapshot,destination,expected_digest):
    if snapshot.name.startswith('.partial-') or snapshot.is_symlink(): raise RuntimeError('incomplete or unsafe snapshot')
    manifest_path=snapshot/'manifest.json'; marker=snapshot/'COMPLETE'
    if manifest_path.is_symlink() or marker.is_symlink(): raise RuntimeError('unsafe snapshot metadata')
    raw=manifest_path.read_bytes()
    if sha(raw)!=expected_digest or marker.read_text()!=expected_digest: raise RuntimeError('manifest digest mismatch')
    manifest=json.loads(raw)
    if manifest['snapshot']!=snapshot.name or manifest['schema']!=1: raise RuntimeError('snapshot identity mismatch')
    if destination.resolve().is_relative_to(Path(manifest['source']).resolve()): raise RuntimeError('restore into original source is forbidden')
    entries=manifest['files']; safe_rel_paths=[safe_rel(name) for name in entries]
    if len(set(safe_rel_paths))!=len(entries): raise RuntimeError('duplicate destination path')
    payload=snapshot/'files'
    if payload.is_symlink() or not payload.is_dir(): raise RuntimeError('unsafe payload root')
    verify_payload(payload,entries)
    if destination.exists() or destination.is_symlink(): raise FileExistsError('restore destination exists')
    staging=new_restore_destination(destination)
    for name,record in entries.items():
        relative=safe_rel(name); raw,actual,_=file_record(payload/relative)
        if actual['sha256']!=record['sha256']: raise RuntimeError('source changed during restore')
        path=staging/relative; path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        write_file(path,raw); os.chmod(path,record['mode'] & 0o777)
    verify_payload(staging,entries)
    for name,record in entries.items():
        if stat.S_IMODE((staging/safe_rel(name)).stat().st_mode)!=record['mode'] & 0o777: raise RuntimeError('restore mode mismatch')
    sync_tree(staging); publish_restored(staging,destination)
    return {'result':'PASS','snapshot':manifest['snapshot'],'files':len(entries),'bytes':manifest['bytes'],'manifest_sha256':expected_digest,'destination':str(destination)}

def main():
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest='command',required=True)
    b=sub.add_parser('backup'); b.add_argument('--scope',required=True); b.add_argument('--source',type=absolute,required=True); b.add_argument('--state',type=absolute,required=True); mount_arguments(b)
    r=sub.add_parser('restore'); r.add_argument('--snapshot',type=absolute,required=True); r.add_argument('--destination',type=absolute,required=True); r.add_argument('--manifest-sha256',required=True); mount_arguments(r)
    args=p.parse_args(); policy=mount_policy(args)
    if args.command=='backup':
        try: result=backup(args.source,args.target,args.state,args.scope,policy=policy)
        except SourceDrift: result=backup(args.source,args.target,args.state,args.scope,policy=policy)
    else:
        mount(args.target,policy)
        boundary=(args.target/'agentdock-memory-backups').resolve(strict=True)
        if not args.snapshot.resolve(strict=True).is_relative_to(boundary) or args.destination.resolve().is_relative_to(args.target.resolve()): raise RuntimeError('snapshot/destination outside restore contract')
        result=restore(args.snapshot,args.destination,args.manifest_sha256)
    print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__': main()
