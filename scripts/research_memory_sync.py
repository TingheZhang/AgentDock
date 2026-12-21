"""Project-scoped evidence validation and a review-only stdio MCP gateway."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

MAX = 1024 * 1024
DOI = re.compile(r'10\.\d{4,9}/[-._;()/:A-Z0-9]+', re.I)
PMID = re.compile(r'(?:PMID\s*[:：]\s*|pubmed\.ncbi\.nlm\.nih\.gov/)(\d+)', re.I)
URL = re.compile(r'https?://[^\s<>\[\]`";；，。！？、]+', re.I)
FIELDS = {'title','year','author_claim','relevant_content','position','limitations','association','source_type','verification_date','mendeley_id'}
LAYERS = {'L0','L1','L2','L3','L4','L5'}


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def identifiers(text):
    return tuple(set(values) for values in ([v.rstrip('.,;)').lower() for v in DOI.findall(text)], PMID.findall(text), [v.rstrip('.,;)') for v in URL.findall(text)]))


def literature_index(raw):
    entries = {}
    for section in re.split(r'(?m)(?=^### LIT-[A-Za-z0-9_-]+\b)', raw.decode('utf-8'))[1:]:
        key = re.match(r'### (LIT-[A-Za-z0-9_-]+)', section)[1]
        if key in entries: raise ValueError('duplicate canonical LIT ID')
        lines = '\n'.join(line for line in section.splitlines() if re.match(r'^- (?:`?(?:doi|pmid|source_url|title_as_recorded)`?\s*:|Title:|Source:|Verified publisher title:)', line,re.I))
        entries[key] = (identifiers(lines), sha(section.encode()), lines.casefold())
    return entries


def validate(source, l2, candidate, project, source_id):
    if not isinstance(candidate,dict) or set(candidate)!={'project','source_id','source_sha256','l2_sha256','mentions','routes'}:
        raise ValueError('unexpected candidate fields')
    if (candidate['project'],candidate['source_id'],candidate['source_sha256'],candidate['l2_sha256'])!=(project,source_id,sha(source),sha(l2)):
        raise ValueError('project/source/version mismatch')
    lines = [line for line in source.decode('utf-8').splitlines() if line.strip()]
    if len(lines)!=len(set(lines)): raise ValueError('identical source lines require separate source IDs or disambiguation')
    actual = set(lines); index = literature_index(l2); mentions=[]; seen=set()
    if not isinstance(candidate['mentions'],list) or not isinstance(candidate['routes'],list):raise ValueError('lists required')
    for item in candidate['mentions']:
        if set(item)!={'excerpt','fields','evidence_state'} or item['excerpt'] not in actual or item['excerpt'] in seen:
            raise ValueError('invalid or repeated literal excerpt')
        excerpt=item['excerpt']; seen.add(excerpt); fields=item['fields']
        if item['evidence_state']!='pending_review' or not isinstance(fields,dict) or set(fields)-FIELDS or any(not isinstance(v,str) or not v or v not in excerpt for v in fields.values()):
            raise ValueError('unanchored field or invalid evidence status')
        ids=identifiers(excerpt)
        matches=sorted(k for k,(known,_,_) in index.items() if any(a&b for a,b in zip(ids,known)))
        title=fields.get('title','').casefold().strip(); year=fields.get('year','')
        bibliography=sorted(k for k,(_,_,text) in index.items() if not matches and len(title)>=8 and year and title in text and year in text)
        mentions.append({'excerpt':excerpt,'excerpt_sha256':sha(excerpt.encode()),'fields':fields,'evidence_state':'pending_review','identifiers':[sorted(x) for x in ids],'matches':matches,'bibliographic_candidates':bibliography,'disposition':'conflict' if len(matches)>1 else 'existing_candidate' if matches else 'unresolved_candidate','protected_record_sha256':{k:index[k][1] for k in matches}})
    routes=set()
    for route in candidate['routes']:
        if set(route)!={'excerpt','layer'} or route['excerpt'] not in actual or route['layer'] not in LAYERS or (route['excerpt'],route['layer']) in routes:
            raise ValueError('invalid or repeated route')
        routes.add((route['excerpt'],route['layer']))
    if actual!={text for text,_ in routes}:raise ValueError('source lines omitted from routes')
    if seen!={text for text,layer in routes if layer=='L2'}:raise ValueError('literature and L2 routes differ')
    if not {line for line in actual if any(identifiers(line))}<=seen:raise ValueError('explicit reference omitted')
    known_groups={k:[m['excerpt_sha256'] for m in mentions if m['matches']==[k]] for k in index}
    unresolved={}
    for m in mentions:
        if not m['matches'] and len(m['identifiers'][0])==1: unresolved.setdefault(m['identifiers'][0][0],[]).append(m['excerpt_sha256'])
    handoffs=[text for text,layer in sorted(routes) if layer=='L5']
    if len(handoffs)>1 or any(len(text)>512 for text in handoffs):raise ValueError('L5 handoff must be one bounded line')
    return {'project':project,'source_id':source_id,'source_sha256':sha(source),'l2_sha256':sha(l2),'status':'pending_review','mentions':mentions,'routes':[{'excerpt':text,'layer':layer} for text,layer in sorted(routes)],'existing_lit_groups':{k:v for k,v in known_groups.items() if v},'unresolved_doi_groups':unresolved,'l5_handoff_candidate':handoffs[0] if handoffs else None}


class Gate:
    def __init__(self, manifest, read_only=False):
        path=Path(manifest).resolve(); self.root=path.parent
        self.read_only=read_only
        self.spec=json.loads(path.read_text(encoding='utf-8'))
        if set(self.spec)!={'project','source_id','source','l2','source_sha256','l2_sha256','pending_dir'}:raise ValueError('invalid manifest fields')
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}',self.spec['project']) or not isinstance(self.spec['source_id'],str) or not 0<len(self.spec['source_id'])<=256:raise ValueError('invalid project/source ID')
        self.source=self.bound_path(self.spec['source']); self.l2=self.bound_path(self.spec['l2']); self.pending=self.bound_path(self.spec['pending_dir'])
        if self.source==self.l2 or not self.source.is_file() or not self.l2.is_file() or self.pending in (self.source,self.l2):raise ValueError('invalid manifest paths')
        if self.pending==self.root or self.source.is_relative_to(self.pending) or self.l2.is_relative_to(self.pending):raise ValueError('pending directory must be separate')
        self.key=sha((self.spec['project']+'\0'+self.spec['source_id']+'\0'+self.spec['source_sha256']).encode())
        self.context_read=False

    def bound_path(self,value):
        path=Path(value)
        if path.is_absolute() or '..' in path.parts or not path.parts:raise ValueError('manifest paths must be relative and contained')
        raw=self.root/path; resolved=raw.resolve()
        if not resolved.is_relative_to(self.root) or raw.resolve()!=raw.absolute():raise ValueError('symlink or escaped path')
        for parent in (raw,*raw.parents):
            if parent==self.root:break
            if parent.is_symlink() or (hasattr(parent,'is_junction') and parent.is_junction()):raise ValueError('symlink or junction forbidden')
        return resolved

    def bound_bytes(self):
        if self.bound_path(self.spec['source'])!=self.source or self.bound_path(self.spec['l2'])!=self.l2:raise ValueError('bound source path changed')
        with self.source.open('rb') as stream:source=stream.read(MAX+1)
        with self.l2.open('rb') as stream:l2=stream.read(MAX+1)
        if len(source)>MAX or len(l2)>MAX:raise ValueError('source or L2 too large')
        if (sha(source),sha(l2))!=(self.spec['source_sha256'],self.spec['l2_sha256']):raise ValueError('trusted source version drift')
        return source,l2

    def context(self):
        source,l2=self.bound_bytes(); self.context_read=True
        return {**{k:self.spec[k] for k in ('project','source_id','source_sha256','l2_sha256')},'source':source.decode('utf-8'),'l2':l2.decode('utf-8'),'status':'review_only',
                'candidate_contract':{'keys':['project','source_id','source_sha256','l2_sha256','mentions','routes'],
                'mentions':'Each mention requires exact whole source-line excerpt, fields object of literal substrings, evidence_state pending_review. Allowed fields: '+', '.join(sorted(FIELDS)),
                'routes':'Every nonempty source line as exact excerpt with layer L0 navigation, L1 current state, L2 literature, L3 internal experiments/negative/decisions, L4 history, L5 temporary bounded handoff. Every literature mention must have an L2 route. No literature means empty mentions. All evidence pending review.',
                'next':'Call validate_sync(candidate) and submit_sync(candidate) to stage the immutable review candidate, then read_sync_receipt.'}}

    def check(self,candidate):
        if not self.context_read:raise ValueError('read bound context first')
        source,l2=self.bound_bytes()
        return validate(source,l2,candidate,self.spec['project'],self.spec['source_id'])

    def receipt(self):
        source,l2=self.bound_bytes(); path=self.pending/(self.key+'.json')
        if not self.pending.exists():return {'status':'empty'}
        if self.bound_path(self.spec['pending_dir'])!=self.pending or path.is_symlink():raise ValueError('pending path changed')
        if not path.exists():return {'status':'empty'}
        body=path.read_bytes(); result=json.loads(body)
        if (result.get('project'),result.get('source_id'),result.get('source_sha256'),result.get('l2_sha256'))!=tuple(self.spec[k] for k in ('project','source_id','source_sha256','l2_sha256')):raise ValueError('receipt identity mismatch')
        candidate={k:result[k] for k in ('project','source_id','source_sha256','l2_sha256','routes')}
        candidate['mentions']=[{k:item[k] for k in ('excerpt','fields','evidence_state')} for item in result['mentions']]
        if validate(source,l2,candidate,self.spec['project'],self.spec['source_id'])!=result:raise ValueError('stored candidate no longer validates')
        return {'status':'pending_review','receipt_id':self.key,'sha256':sha(body),'candidate':result}

    def submit(self,candidate):
        if self.read_only:raise ValueError('read-only receipt gate')
        result=self.check(candidate); data=json.dumps(result,ensure_ascii=False,sort_keys=True,indent=2).encode()
        self.pending.mkdir(parents=True,exist_ok=True)
        if self.bound_path(self.spec['pending_dir'])!=self.pending:raise ValueError('pending directory changed')
        path=self.pending/(self.key+'.json'); temp=self.pending/(self.key+'.'+os.urandom(8).hex()+'.tmp')
        try:
            with temp.open('xb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
            self.bound_bytes()
            try:os.link(temp,path)
            except FileExistsError:
                if path.is_symlink() or path.read_bytes()!=data:raise ValueError('existing evidence differs; manual review required')
        finally:temp.unlink(missing_ok=True)
        return self.receipt()


def schema(props):return {'type':'object','properties':props,'required':list(props),'additionalProperties':False}
TOOLS=[{'name':name,'description':description,'inputSchema':schema(props)} for name,description,props in [('read_sync_context','Read bound source and current literature snapshot',{}),('validate_sync','Validate candidate without writing',{'candidate':{'type':'object'}}),('submit_sync','Store immutable local pending-review candidate',{'candidate':{'type':'object'}}),('read_sync_receipt','Read the bound pending-review candidate',{})]]


def dispatch(gate, name, args):
    expected={'read_sync_context':set(),'validate_sync':{'candidate'},'submit_sync':{'candidate'},'read_sync_receipt':set()}
    if gate.read_only and name!='read_sync_receipt':raise ValueError('read-only receipt gate')
    if name not in expected or not isinstance(args,dict) or set(args)!=expected[name]:raise ValueError('tool or arguments not allowed')
    return {'read_sync_context':lambda:gate.context(),'validate_sync':lambda:gate.check(args['candidate']),'submit_sync':lambda:gate.submit(args['candidate']),'read_sync_receipt':lambda:gate.receipt()}[name]()


def serve(gate):
    for raw in sys.stdin.buffer:
        request=None
        try:
            if len(raw)>MAX:raise ValueError('request too large')
            request=json.loads(raw); method=request.get('method'); params=request.get('params',{})
            if 'id' not in request:continue
            if method=='initialize':result={'protocolVersion':params.get('protocolVersion','2025-06-18'),'capabilities':{'tools':{}},'serverInfo':{'name':'research-memory-sync','version':'1'}}
            elif method=='tools/list':result={'tools':[tool for tool in TOOLS if not gate.read_only or tool['name']=='read_sync_receipt']}
            elif method=='tools/call':result={'content':[{'type':'text','text':json.dumps(dispatch(gate,params['name'],params.get('arguments',{})),ensure_ascii=False)}]}
            elif method=='ping':result={}
            else:raise ValueError('unsupported method')
            reply={'jsonrpc':'2.0','id':request['id'],'result':result}
        except (ValueError,TypeError,KeyError,AttributeError,OSError) as exc:
            reply={'jsonrpc':'2.0','id':request.get('id') if isinstance(request,dict) else None,'error':{'code':-32602,'message':str(exc)}}
        print(json.dumps(reply,ensure_ascii=False),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('--manifest',required=True,type=Path); parser.add_argument('--candidate',type=Path,help='Validate JSON candidate without writing; omit for MCP stdio');parser.add_argument('--read-only',action='store_true',help='Expose only the persisted receipt tool')
    args=parser.parse_args(); gate=Gate(args.manifest,args.read_only)
    if args.candidate:gate.context();print(json.dumps(gate.check(json.loads(args.candidate.read_text(encoding='utf-8'))),ensure_ascii=False,indent=2))
    else:serve(gate)


if __name__=='__main__':main()
