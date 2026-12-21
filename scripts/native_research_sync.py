"""Select the project skill via Codex's native app-server; stage a memory candidate."""
from __future__ import annotations

import argparse
import json
import queue
import re
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path

GATE=Path(__file__).resolve().with_name('research_memory_sync.py')
TOOLS=('read_sync_context','validate_sync','submit_sync','read_sync_receipt')


def intent(text):
    if re.search(r'读回|核对.*回执|read\s*back|read\s+.*receipt',text,re.I):return 'readback'
    if re.search(r'同步.*(?:记忆|文献)|(?:记录|更新).*文献|research.*memory.*sync|sync.*(?:research memory|literature)',text,re.I):return 'sync'
    raise ValueError('request does not express research memory synchronization or receipt readback')


def choose_skill(entries,path):
    enabled=[entry for entry in entries if entry.get('name')=='platform-core-ops' and entry.get('enabled')]
    if len(enabled)!=1 or Path(enabled[0]['path']).resolve()!=path.resolve():raise ValueError('native skill catalog is missing the exact unique requested candidate')
    return {'type':'skill','name':enabled[0]['name'],'path':enabled[0]['path']}


def allowed_tools(mode):
    return ('read_sync_receipt',) if mode=='readback' else TOOLS


class Client:
    def __init__(self,argv,cwd):
        self.process=subprocess.Popen(argv,cwd=cwd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,encoding='utf-8',bufsize=1)
        self.queue=queue.Queue();self.seq=0;self.items=[];self.turns={};self.denials=[]
        def pump():
            for line in self.process.stdout:
                try:self.queue.put(json.loads(line))
                except ValueError:pass
            self.queue.put({'eof':True})
        threading.Thread(target=pump,daemon=True).start()
    def send(self,value):self.process.stdin.write(json.dumps(value,ensure_ascii=False)+'\n');self.process.stdin.flush()
    def receive(self,deadline):
        msg=self.queue.get(timeout=max(.1,deadline-time.monotonic()))
        if msg.get('eof'):raise RuntimeError('Codex app-server exited')
        if 'id' in msg and 'method' in msg:
            self.denials.append(msg['method']);self.send({'jsonrpc':'2.0','id':msg['id'],'error':{'code':-32000,'message':'Additional approval not authorized'}})
        elif msg.get('method')=='item/completed':self.items.append(msg['params']['item'])
        elif msg.get('method')=='turn/completed':self.turns[msg['params']['turn']['id']]=msg['params']['turn']
        return msg
    def call(self,method,params,timeout=60):
        self.seq+=1;self.send({'jsonrpc':'2.0','id':self.seq,'method':method,'params':params});deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            msg=self.receive(deadline)
            if msg.get('id')==self.seq and 'method' not in msg:
                if 'error' in msg:raise RuntimeError(method+' failed')
                return msg['result']
        raise TimeoutError(method)
    def close(self):
        self.process.stdin.close()
        try:self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:self.process.terminate();self.process.wait(timeout=10)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--workspace',type=Path,required=True);p.add_argument('--skill',type=Path,required=True,help='Exact SKILL.md selected from the native catalog')
    p.add_argument('--manifest',type=Path,required=True);p.add_argument('--request',required=True);p.add_argument('--codex',default='codex');p.add_argument('--timeout',type=int,default=420)
    p.add_argument('--disable-skill',action='append',type=Path,default=[],help='Explicit same-name duplicate SKILL.md to disable only for this process')
    a=p.parse_args(); mode=intent(a.request);workspace=a.workspace.resolve();skill=a.skill.resolve();manifest=a.manifest.resolve()
    if not workspace.is_dir() or skill.name!='SKILL.md' or not skill.is_file() or not manifest.is_file():raise ValueError('invalid scoped paths')
    # The already-reviewed manifest governs the only write path. No server URL or credential defaults.
    enabled=allowed_tools(mode)
    gate_args=[str(GATE),'--manifest',str(manifest)]+(['--read-only'] if mode=='readback' else [])
    options={'approval_policy':'never','sandbox_mode':'read-only','mcp_servers.research_sync.command':sys.executable,'mcp_servers.research_sync.args':gate_args,'mcp_servers.research_sync.enabled_tools':list(enabled),'mcp_servers.research_sync.required':True}
    for tool in enabled:options[f'mcp_servers.research_sync.tools.{tool}.approval_mode']='approve'
    config=Path.home()/'.codex/config.toml'
    if config.exists():
        for name in tomllib.loads(config.read_text(encoding='utf-8')).get('mcp_servers',{}):
            if name!='research_sync':options[f'mcp_servers.{name}.enabled']=False
    argv=[a.codex,'app-server','--stdio']
    for key,value in options.items():argv.extend(['-c',key+'='+json.dumps(value)])
    if a.disable_skill:
        duplicates=[path.resolve() for path in a.disable_skill]
        if any(path==skill or path.name!='SKILL.md' or not path.is_file() for path in duplicates):raise ValueError('invalid duplicate skill path')
        argv.extend(['-c','skills.config=['+','.join('{path='+json.dumps(str(path))+',enabled=false}' for path in duplicates)+']'])
    client=Client(argv,workspace)
    try:
        client.call('initialize',{'clientInfo':{'name':'research-memory-native','version':'1'},'capabilities':{'experimentalApi':True}})
        client.send({'jsonrpc':'2.0','method':'initialized','params':{}})
        scan=client.call('skills/list',{'cwds':[str(workspace)],'forceReload':True})
        selected=choose_skill([s for group in scan['data'] for s in group['skills']],skill)
        thread=client.call('thread/start',{'cwd':str(workspace),'approvalPolicy':'never','sandbox':'read-only','ephemeral':True})['thread']['id']
        turn=client.call('turn/start',{'threadId':thread,'input':[{'type':'text','text':a.request,'text_elements':[]},selected]})['turn']['id']
        deadline=time.monotonic()+a.timeout
        while turn not in client.turns and time.monotonic()<deadline:client.receive(deadline)
        if turn not in client.turns or client.turns[turn]['status']!='completed':raise RuntimeError('native turn failed or timed out')
        receipt_tool='submit_sync' if mode=='sync' else 'read_sync_receipt'
        receipts=[item for item in client.items if item.get('type')=='mcpToolCall' and item.get('server')=='research_sync' and item.get('tool')==receipt_tool and item.get('status')=='completed']
        if not receipts:raise RuntimeError('no actual gated receipt')
        receipt=json.loads(receipts[-1]['result']['content'][0]['text'])
        if receipt.get('status')!='pending_review':raise RuntimeError('no persisted pending-review candidate')
        print(json.dumps({'status':'pending_review','thread_id':thread,'turn_id':turn,'native_skill':selected['path'],'receipt_id':receipt['receipt_id'],'sha256':receipt['sha256'],'denied_requests':client.denials},ensure_ascii=False,indent=2))
    finally:client.close()


if __name__=='__main__':main()
