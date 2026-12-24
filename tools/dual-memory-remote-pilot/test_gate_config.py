import importlib.util,json,tempfile,unittest,threading,time
from urllib.request import Request,urlopen
from urllib.request import ProxyHandler
from urllib.error import HTTPError
from http.server import BaseHTTPRequestHandler,HTTPServer
from pathlib import Path
P=Path(__file__).with_name('structured_gate.py'); spec=importlib.util.spec_from_file_location('gate',P); gate=importlib.util.module_from_spec(spec); spec.loader.exec_module(gate)
def start_server(server):
  thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
  def stop():
    server.shutdown(); server.server_close(); thread.join(timeout=2)
  return stop

class T(unittest.TestCase):
  def test_explicit_config_isolated_and_duplicate_rejected(self):
    root=Path(tempfile.mkdtemp()); data=root/'data'; creds=root/'creds'; (data/'auth-tokens').mkdir(parents=True); creds.mkdir(); (root/'logs').mkdir()
    (data/'auth-tokens'/'default').write_text('root-secret');
    for n,t in [('client-a','a-secret'),('client-b','b-secret')]: (creds/(n+'.json')).write_text(json.dumps({'token':t}))
    cfg={'root':str(root),'data':str(data),'credentials':str(creds),'ledger':str(root/'logs/l.json'),'audit':str(root/'logs/a.jsonl'),'backend_url':'http://127.0.0.1:18080/mcp','bind':'127.0.0.1','port':18081,'workspace':'w','project':'p','root_token_file':str(data/'auth-tokens/default'),'clients':[{'owner':'client-a','token_file':str(creds/'client-a.json')},{'owner':'client-b','token_file':str(creds/'client-b.json')}]}; cp=root/'c.json'; cp.write_text(json.dumps(cfg)); gate.configure(cp); self.assertEqual(gate.WORKSPACE,'w'); self.assertEqual(gate.PROJECT,'p'); self.assertEqual(len(gate.CLIENTS),2)
    
  def test_duplicate_owner_fails_closed(self):
    with self.assertRaises(ValueError): gate.configure({'x':1})
  def test_backend_headers_and_create_only(self):
    got={}
    class H(BaseHTTPRequestHandler):
      def do_POST(self):
        got['accept']=self.headers.get('Accept'); got['body']=json.loads(self.rfile.read(int(self.headers['Content-Length']))); raw=json.dumps({'result':{'content':[{'text':json.dumps({'page_id':'p1'})}]}}).encode(); self.send_response(200); self.send_header('Content-Length',str(len(raw))); self.end_headers(); self.wfile.write(raw)
      def log_message(self,*a): pass
    s=HTTPServer(('127.0.0.1',0),H); self.addCleanup(start_server(s)); old_backend=gate.BACKEND; old_token=gate.ROOT_TOKEN; old=gate.build_opener; self.addCleanup(setattr,gate,'BACKEND',old_backend); self.addCleanup(setattr,gate,'ROOT_TOKEN',old_token); self.addCleanup(setattr,gate,'build_opener',old); gate.BACKEND=f'http://127.0.0.1:{s.server_port}/mcp'; gate.ROOT_TOKEN='synthetic'; seen=[]; gate.build_opener=lambda *handlers: (seen.extend(handlers) or old(*handlers)); out=gate.backend('tools/call',{'_name':'memory_write_page','create_only':True}); self.assertEqual(out['page_id'],'p1'); self.assertIn('application/json',got['accept']); self.assertTrue(got['body']['params']['arguments']['create_only']); self.assertTrue(any(isinstance(h,ProxyHandler) and h.proxies=={} for h in seen))
  def test_unsafe_backend_urls_fail_closed(self):
    root=Path(tempfile.mkdtemp()); data=root/'data'; creds=root/'creds'; (data/'auth-tokens').mkdir(parents=True); creds.mkdir(); (root/'logs').mkdir(); (data/'auth-tokens'/'default').write_text('r'); (creds/'client-a.json').write_text('{"token":"a"}')
    base={'root':str(root),'data':str(data),'credentials':str(creds),'ledger':str(root/'logs/l'),'audit':str(root/'logs/a'),'backend_url':'http://127.0.0.1:1/mcp','bind':'127.0.0.1','port':18081,'workspace':'w','project':'p','root_token_file':str(data/'auth-tokens/default'),'clients':[{'owner':'client-a','token_file':str(creds/'client-a.json')}]}
    for bad in ('http://localhost:1/mcp','http://127.0.0.1:1/mcp?x=1','http://user:pw@127.0.0.1:1/mcp','https://127.0.0.1:1/mcp','http://127.0.0.1:1/redirect'):
      with self.subTest(bad=bad):
        cfg=dict(base); cfg['backend_url']=bad
        with self.assertRaises(ValueError): gate.configure(cfg)
    cfg=dict(base); cfg['bind']='::1'
    with self.assertRaises(ValueError): gate.configure(cfg)
  def test_audit_contract_ordered_timestamps(self):
    root=Path(tempfile.mkdtemp()); gate.AUDIT=root/'audit.jsonl'; gate.audit({'request_id':'e1','event_id':'e1','session_id':'s1','owner':'client-a','received_ns':10,'completed_ns':20,'status':'stored'})
    row=json.loads(gate.AUDIT.read_text()); self.assertEqual(set(row),{'request_id','event_id','session_id','owner','received_ns','completed_ns','status'}); self.assertLessEqual(row['received_ns'],row['completed_ns'])
  def test_audit_received_precedes_delayed_backend(self):
    root=Path(tempfile.mkdtemp()); (root/'logs').mkdir(); gate.ROOT=root; gate.LEDGER=root/'ledger.json'; gate.AUDIT=root/'logs/audit.jsonl'; gate.CLIENTS={'tok':'client-a'}; gate.WORKSPACE='w'; gate.PROJECT='p'; marks=[]
    old=gate.backend; self.addCleanup(setattr,gate,'backend',old)
    def fake(*a,**k): marks.append(time.time_ns()); time.sleep(.03); return {'page_id':'p1'}
    gate.backend=fake; s=HTTPServer(('127.0.0.1',0),gate.Gate); self.addCleanup(start_server(s)); payload={k:('evt-delay' if k=='event_id' else ('ses-delay' if k=='session_id' else 'v')) for k in gate.FIELDS}; req=Request(f'http://127.0.0.1:{s.server_port}/handoff',data=json.dumps(payload).encode(),headers={'Authorization':'Bearer tok','Content-Type':'application/json'}); self.assertEqual(urlopen(req).status,201); row=json.loads(gate.AUDIT.read_text()); self.assertLessEqual(row['received_ns'],marks[0]); self.assertLessEqual(marks[0],row['completed_ns'])
  def test_receiver_reads_sender_by_event_id(self):
    root=Path(tempfile.mkdtemp()); gate.ROOT=root; gate.LEDGER=root/'ledger.json'; gate.AUDIT=root/'audit.jsonl'; gate.CLIENTS={'send-token':'sender','receive-token':'receiver'}; gate.WORKSPACE='w'; gate.PROJECT='p'
    gate.backend=lambda name,args: {'page_id':'page-evt-cross','body':'摘要：中文交接'} if args.get('_name')=='memory_read_page' else {'page_id':'page-evt-cross'}
    s=HTTPServer(('127.0.0.1',0),gate.Gate); self.addCleanup(start_server(s)); payload={k:('evt-cross' if k=='event_id' else ('sess-cross' if k=='session_id' else '中文')) for k in gate.FIELDS}; req=Request(f'http://127.0.0.1:{s.server_port}/handoff',data=json.dumps(payload,ensure_ascii=False).encode(),headers={'Authorization':'Bearer send-token','Content-Type':'application/json'}); self.assertEqual(urlopen(req).status,201); read=Request(f'http://127.0.0.1:{s.server_port}/handoff?event_id=evt-cross',headers={'Authorization':'Bearer receive-token'}); result=json.loads(urlopen(read).read()); self.assertEqual(result['owner'],'sender'); self.assertEqual(result['event_id'],'evt-cross'); self.assertIn('中文交接',result['body'])
  def test_retry_after_lost_ledger_write_is_recovered(self):
    root=Path(tempfile.mkdtemp()); gate.LEDGER=root/'ledger.json'; gate.AUDIT=root/'audit.jsonl'; gate.CLIENTS={'tok':'client-a','tok-b':'client-b'}; gate.WORKSPACE='w'; gate.PROJECT='p'
    for name in ('backend','save_ledger'): self.addCleanup(setattr,gate,name,getattr(gate,name))
    pages={}; down=[False]
    def fake(method,args):
      if down[0]: raise RuntimeError('down')
      if args['_name']=='memory_read_page': return {'page_id':'p1','body':pages[args['path']]}
      if args['path'] in pages: raise RuntimeError('exists')
      pages[args['path']]=args['body']; return {'page_id':'p1'}
    gate.backend=fake; real=gate.save_ledger
    def fail(value): raise OSError('disk full')
    s=HTTPServer(('127.0.0.1',0),gate.Gate); s.handle_error=lambda *a:None; self.addCleanup(start_server(s))
    def send(token='tok',**change):
      body={**{k:'evt-lost' if k=='event_id' else 'ses-lost' if k=='session_id' else 'v' for k in gate.FIELDS},**change}
      try: return urlopen(Request(f'http://127.0.0.1:{s.server_port}/handoff',data=json.dumps(body).encode(),headers={'Authorization':'Bearer '+token}),timeout=5).status
      except HTTPError as e: e.close(); return e.code
    gate.save_ledger=fail
    with self.assertRaises(OSError): send()
    gate.save_ledger=real
    self.assertEqual(send(summary='changed'),409); self.assertEqual(send('tok-b'),409)
    down[0]=True; self.assertEqual(send(),502); down[0]=False
    self.assertEqual(send(),201); self.assertEqual(send(),200); self.assertEqual(json.loads(gate.LEDGER.read_text())['evt-lost']['page_id'],'p1')
if __name__=='__main__': unittest.main()
