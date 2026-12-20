#!/usr/bin/env python3
"""Read-only consistency report for one canonical memory project."""
import argparse
import collections
import hashlib
import json
import os
import posixpath
import re
import subprocess
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml=None

sha=lambda raw:hashlib.sha256(raw).hexdigest()

def parse(raw):
    text=raw.decode('utf-8-sig'); meta={}; body=text
    match=re.match(r'^---\s*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)',text,re.S)
    if match:
        if yaml is None: raise RuntimeError('PyYAML unavailable')
        meta=yaml.safe_load(match.group(1)) or {}; body=text[match.end():]
        if not isinstance(meta,dict): raise ValueError('invalid frontmatter mapping')
    elif text.startswith('---\n') or text.startswith('---\r\n'):
        raise ValueError('unclosed frontmatter')
    return meta,body

def analyze(root,readme_limit=3000,project_prefix="projects/example"):
    issues=collections.defaultdict(list); docs={}; paths={}; aliases=collections.defaultdict(set); claims={}; relations=[]
    def walk_error(error): issues['scan_error'].append(type(error).__name__)
    files=[]
    if not root.is_dir() or root.is_symlink(): issues['scan_error'].append('missing_or_symlink_root')
    else:
        for current,dirs,names in os.walk(root,followlinks=False,onerror=walk_error):
            directory=Path(current)
            for name in dirs[:]:
                if (directory/name).is_symlink(): issues['scan_error'].append('symlink_directory'); dirs.remove(name)
                elif name in ('.git','.basic-memory','.backlog'): dirs.remove(name)
            files.extend(directory/name for name in names if name.endswith('.md'))
    for path in sorted(files):
        if path.is_symlink(): issues['scan_error'].append('symlink_note'); continue
        name=path.relative_to(root).as_posix()
        try: raw=path.read_bytes(); meta,body=parse(raw)
        except Exception as exc: issues['parse_error'].append({'path':name,'kind':type(exc).__name__}); continue
        docs[name]=(path,meta,body); paths[name]=sha(raw)
        if not body.strip(): issues['empty_body'].append(name)
        if path.name.casefold()=='readme.md' and len(body)>readme_limit: issues['readme_long'].append({'path':name,'chars':len(body)})
        for value in (name,str(Path(name).with_suffix('')),path.stem,meta.get('title'),meta.get('permalink')):
            if isinstance(value,str) and value.strip(): aliases[value.casefold().strip()].add(name)
        if not meta.get('status'): issues['status_missing'].append(name)
        if not meta.get('claim_id') and not isinstance(meta.get('claims'),list): issues['claim_metadata_unknown'].append(name)
        declared=meta.get('claims',[]) if isinstance(meta.get('claims'),list) else []
        if meta.get('claim_id'): declared=[meta]+declared
        for claim in declared:
            if not isinstance(claim,dict) or not isinstance(claim.get('claim_id'),str): issues['claim_metadata_invalid'].append(name); continue
            cid=claim['claim_id']
            if cid in claims: issues['duplicate_claim_id'].append(cid); continue
            claims[cid]=(name,claim)
            previous=claim.get('supersedes',[])
            if isinstance(previous,str): previous=[previous]
            if isinstance(previous,list): relations.extend((cid,other) for other in previous if isinstance(other,str))
        dependencies=meta.get('dependencies')
        if isinstance(dependencies,list): deps=dependencies
        elif 'source_path' in meta and 'source_sha256' in meta: deps=[meta]
        else: issues['source_binding_unknown'].append(name); deps=[]
        for dep in deps:
            if not isinstance(dep,dict): issues['source_binding_unknown'].append(name); continue
            target=dep.get('source_path',dep.get('path')); digest=dep.get('source_sha256',dep.get('sha256'))
            if not isinstance(target,str) or not isinstance(digest,str) or not re.fullmatch('[a-fA-F0-9]{64}',digest): issues['source_binding_unknown'].append(name); continue
            if target.startswith(project_prefix+'/'): target=target.removeprefix(project_prefix+'/')
            resolved=(root/target).resolve()
            if not resolved.is_relative_to(root.resolve()) or not resolved.is_file(): issues['source_unavailable'].append(name); continue
            if sha(resolved.read_bytes())!=digest.lower(): issues['stale_source'].append(name)
    permalinks=collections.defaultdict(list)
    for name,(_,meta,_) in docs.items():
        if isinstance(meta.get('permalink'),str): permalinks[meta['permalink'].casefold()].append(name)
    for value,names in permalinks.items():
        if len(names)>1: issues['duplicate_permalink'].append(names)
    inbound=set()
    for name,(_,meta,body) in docs.items():
        for wiki,markdown in re.findall(r'\[\[([^\]]+)\]\]|\]\(([^)]+)\)',body):
            token=urllib.parse.unquote((wiki or markdown).split('|',1)[0].strip())
            if token.startswith(('#','http:','https:','mailto:','file:','/')): continue
            token=token.removeprefix('memory://'); target,_,anchor=token.partition('#')
            if markdown and not target.casefold().endswith('.md'): continue
            if target.startswith('projects/') and not target.startswith(project_prefix+'/'): issues['external_project_link_unverified'].append(name); continue
            target=target.removeprefix(project_prefix+'/')
            norm=posixpath.normpath(posixpath.join(posixpath.dirname(name),target))
            choices=set(aliases.get(target.casefold(),set())) | set(aliases.get(norm.casefold(),set()))
            if len(choices)==1: inbound.update(choices)
            elif len(choices)>1: issues['ambiguous_link'].append({'path':name,'target':target})
            else: issues['unresolved_link'].append({'path':name,'target':target})
            if anchor and choices: issues['anchor_unverified'].append({'path':name,'target':target})
    for name in docs:
        if name not in inbound and Path(name).name.casefold()!='readme.md': issues['no_internal_inbound'].append(name)
    graph=collections.defaultdict(list)
    for newer,older in relations:
        if older not in claims: issues['supersession_target_missing'].append(newer); continue
        graph[newer].append(older)
        new_claim,old_claim=claims[newer][1],claims[older][1]
        def validity(claim): return claim.get('validity',claim.get('conclusion_validity'))
        if validity(old_claim)=='current':
            if validity(new_claim)=='current' and new_claim.get('scope') and new_claim.get('scope')==old_claim.get('scope'):
                issues['superseded_still_current'].append(older)
            else: issues['supersession_applicability_unverified'].append({'newer':newer,'older':older})
    visiting=set(); visited=set()
    def visit(cid):
        if cid in visiting: issues['supersession_cycle'].append(cid); return
        if cid in visited: return
        visiting.add(cid)
        for next_id in graph[cid]: visit(next_id)
        visiting.remove(cid); visited.add(cid)
    for cid in claims: visit(cid)
    return {'notes':len(docs),'scan_status':'NOT_VERIFIED' if yaml is None or issues.get('scan_error') or issues.get('parse_error') else 'PASS','counts':{k:len(v) for k,v in sorted(issues.items())},'issues':dict(issues)},docs

def mcp_readback(docs,project_prefix,endpoint,project_id,samples):
    if not endpoint or not project_id or not samples: return {'status':'NOT_VERIFIED','reason':'explicit MCP readback configuration or samples missing'}
    parsed=urllib.parse.urlsplit(endpoint)
    if parsed.scheme not in ('http','https') or not parsed.hostname: return {'status':'NOT_VERIFIED','reason':'invalid MCP URL'}
    headers={'Content-Type':'application/json','Accept':'application/json, text/event-stream'}
    def rpc(method,params,ident=None):
        req={'jsonrpc':'2.0','method':method,'params':params}
        if ident is not None: req['id']=ident
        with urllib.request.urlopen(urllib.request.Request(endpoint,json.dumps(req).encode(),headers,method='POST'),timeout=15) as response:
            if response.headers.get('Mcp-Session-Id'): headers['Mcp-Session-Id']=response.headers['Mcp-Session-Id']
            raw=response.read().decode()
            if not raw.strip(): return None
            if raw.lstrip().startswith('{'): result=json.loads(raw)
            else: result=next(json.loads(line[6:]) for line in raw.splitlines() if line.startswith('data: ') and json.loads(line[6:]).get('id')==ident)
            if 'error' in result: raise RuntimeError('MCP JSON-RPC error')
            return result.get('result')
    try:
        init=rpc('initialize',{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'memory-consistency-readonly','version':'1'}},1)
        headers['MCP-Protocol-Version']=init['protocolVersion']; rpc('notifications/initialized',{})
        candidates=samples
        if any(name not in docs for name in candidates): return {'status':'NOT_VERIFIED','reason':'configured sample missing'}
        outcomes=[]
        for i,name in enumerate(candidates,2):
            path,meta,body=docs[name]; expected_path=project_prefix+'/'+name
            response=rpc('tools/call',{'name':'read_note','arguments':{'project_id':project_id,'identifier':meta.get('permalink',expected_path),'output_format':'json'}},i)
            if response.get('isError'): raise RuntimeError('read_note error')
            record=response.get('structuredContent',{}).get('result') or response.get('structured_content',{}).get('result')
            if not record: record=json.loads(response['content'][0]['text'])
            match=record.get('file_path')==expected_path and record.get('content','').strip()==body.strip()
            outcomes.append({'path':name,'matches':match})
        return {'status':'PASS' if all(x['matches'] for x in outcomes) else 'MISMATCH','samples':outcomes}
    except Exception as exc: return {'status':'NOT_VERIFIED','reason':type(exc).__name__}

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--root',type=Path,required=True); parser.add_argument('--project-prefix',required=True); parser.add_argument('--report-dir',type=Path,required=True); parser.add_argument('--mcp-url'); parser.add_argument('--project-id'); parser.add_argument('--sample',action='append',default=[]); parser.add_argument('--readme-limit',type=int,default=3000)
    args=parser.parse_args()
    if not args.root.is_absolute() or not args.report_dir.is_absolute() or args.report_dir.resolve().is_relative_to(args.root.resolve()) or args.readme_limit<=0: parser.error('explicit absolute roots, separate private report dir, and positive limit required')
    prefix=Path(args.project_prefix)
    if prefix.is_absolute() or '..' in prefix.parts or prefix.as_posix()!=args.project_prefix or len(prefix.parts)<2: parser.error('explicit relative project prefix required')
    report,docs=analyze(args.root,args.readme_limit,args.project_prefix)
    report['index']=mcp_readback(docs,args.project_prefix,args.mcp_url,args.project_id,args.sample)
    try:
        git=subprocess.check_output(['git','--no-optional-locks','-c','core.fsmonitor=false','-C',str(args.root),'status','--porcelain','-z','--','.'],stderr=subprocess.DEVNULL,timeout=20)
        report['git_dirty_entries']=len([x for x in git.split(b'\0') if x])
    except (OSError,subprocess.SubprocessError): report['git_dirty_entries']=None
    args.report_dir.mkdir(parents=True,exist_ok=True,mode=0o700)
    st=args.report_dir.stat()
    if os.name!='posix' or st.st_uid!=os.getuid() or st.st_mode&0o077 or args.report_dir.is_symlink(): raise RuntimeError('verified private POSIX report dir required')
    path=args.report_dir/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as handle: json.dump(report,handle,ensure_ascii=False,indent=2)
    print(json.dumps({'notes':report['notes'],'scan_status':report['scan_status'],'counts':report['counts'],'git_dirty_entries':report['git_dirty_entries'],'index_status':report['index']['status'],'report':str(path)},ensure_ascii=False))
    if report['scan_status']!='PASS' or report['index']['status']!='PASS': raise SystemExit(2)
if __name__=='__main__': main()
