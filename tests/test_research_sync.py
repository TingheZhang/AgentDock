import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from research_memory_sync import Gate,sha,validate
from native_research_sync import intent,choose_skill,allowed_tools


class ResearchSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.lines=['Navigation','Current progress','First DOI: 10.99999/example','Again DOI: 10.99999/EXAMPLE','Internal test','History','Next agent reviews evidence']
        self.source='\n'.join(self.lines).encode();self.l2=b'### LIT-EXAMPLE-0001\n- DOI: 10.99999/example\n- Title: Synthetic reference\n'
        (self.root/'source.md').write_bytes(self.source);(self.root/'l2.md').write_bytes(self.l2)
        self.manifest={'project':'example','source_id':'fixture','source':'source.md','l2':'l2.md','source_sha256':sha(self.source),'l2_sha256':sha(self.l2),'pending_dir':'pending'}
        self.path=self.root/'manifest.json';self.path.write_text(json.dumps(self.manifest))
        self.candidate={k:self.manifest[k] for k in ('project','source_id','source_sha256','l2_sha256')}
        self.candidate['mentions']=[{'excerpt':line,'fields':{},'evidence_state':'pending_review'} for line in self.lines[2:4]]
        self.candidate['routes']=[{'excerpt':line,'layer':layer} for line,layer in zip(self.lines,['L0','L1','L2','L2','L3','L4','L5'])]

    def test_routes_duplicate_pending_and_replay(self):
        gate=Gate(self.path);self.assertEqual(gate.receipt()['status'],'empty')
        with self.assertRaises(ValueError):gate.submit(self.candidate)
        gate.context();first=gate.submit(self.candidate);second=gate.submit(self.candidate)
        self.assertEqual(first,second);self.assertEqual(len(list((self.root/'pending').glob('*.json'))),1)
        self.assertEqual(len(first['candidate']['existing_lit_groups']['LIT-EXAMPLE-0001']),2)
        self.assertEqual({r['layer'] for r in first['candidate']['routes']},{'L0','L1','L2','L3','L4','L5'})
        self.assertEqual((self.root/'l2.md').read_bytes(),self.l2)

    def test_reject_bad_candidates(self):
        gate=Gate(self.path);gate.context()
        for change in ('wrong_project','wrong_source','drift','omit','upgrade','wrong_route','missing_route','extra','invent'):
            with self.subTest(change=change),self.assertRaises(ValueError):
                c=copy.deepcopy(self.candidate)
                if change=='wrong_project':c['project']='other'
                if change=='wrong_source':c['source_id']='other'
                if change=='drift':c['l2_sha256']='0'*64
                if change=='omit':c['mentions'].pop();c['routes'][3]['layer']='L3'
                if change=='upgrade':c['mentions'][0]['evidence_state']='verified'
                if change=='wrong_route':c['routes'][2]['layer']='L9'
                if change=='missing_route':c['routes'].pop()
                if change=='extra':c['file']='other'
                if change=='invent':c['mentions'][0]['fields']['title']='fake'
                gate.submit(c)
        self.assertFalse((self.root/'pending').exists())
        (self.root/'source.md').write_bytes(self.source+b' drift')
        with self.assertRaises(ValueError):gate.submit(self.candidate)

    def test_path_rejection_and_no_literature(self):
        for path in ('../escape','/absolute'):
            self.path.write_text(json.dumps({**self.manifest,'pending_dir':path}));self.assertRaises(ValueError,Gate,self.path)
        raw=b'No reference'
        (self.root/'source.md').write_bytes(raw)
        manifest={**self.manifest,'source_sha256':sha(raw)};self.path.write_text(json.dumps(manifest))
        c={**self.candidate,'source_sha256':sha(raw),'mentions':[],'routes':[{'excerpt':'No reference','layer':'L1'}]}
        gate=Gate(self.path);gate.context();self.assertEqual(gate.submit(c)['candidate']['mentions'],[])

    def test_stdio_mcp_gate(self):
        calls=[{'jsonrpc':'2.0','id':1,'method':'tools/list','params':{}},{'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'write_note','arguments':{}}},{'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'read_sync_context','arguments':{}}},{'jsonrpc':'2.0','id':4,'method':'tools/call','params':{'name':'submit_sync','arguments':{'candidate':self.candidate}}}]
        proc=subprocess.run([sys.executable,str(ROOT/'scripts/research_memory_sync.py'),'--manifest',str(self.path)],input='bad json\n'+'\n'.join(json.dumps(x) for x in calls)+'\n',capture_output=True,text=True,encoding='utf-8')
        self.assertEqual(proc.returncode,0,proc.stderr);out=[json.loads(x) for x in proc.stdout.splitlines()]
        self.assertIn('error',out[0]);self.assertEqual(len(out[1]['result']['tools']),4);self.assertIn('error',out[2]);self.assertEqual(json.loads(out[4]['result']['content'][0]['text'])['status'],'pending_review')

    def test_native_routing(self):
        self.assertEqual(intent('Sync research memory'),'sync');self.assertEqual(intent('读回同步回执'),'readback')
        self.assertRaises(ValueError,intent,'write a game')
        path=self.root/'SKILL.md';entry={'name':'platform-core-ops','path':str(path),'enabled':True}
        self.assertEqual(choose_skill([entry],path)['type'],'skill')
        self.assertRaises(ValueError,choose_skill,[entry,entry],path);self.assertRaises(ValueError,choose_skill,[],path)
        self.assertEqual(allowed_tools('readback'),('read_sync_receipt',));self.assertNotIn('submit_sync',allowed_tools('readback'))

    def test_receipt_rejects_malformed_and_modified_record(self):
        gate=Gate(self.path);gate.context();result=gate.submit(self.candidate)
        path=self.root/'pending'/(result['receipt_id']+'.json'); original=path.read_bytes()
        for change in ('missing','modified'):
            with self.subTest(change=change):
                bad=json.loads(original)
                if change=='missing':bad.pop('mentions')
                else:bad['mentions'][0]['disposition']='verified'
                path.write_text(json.dumps(bad),encoding='utf-8')
                with self.assertRaises((ValueError,KeyError)):gate.receipt()
        path.write_bytes(original);self.assertEqual(gate.receipt(),result)

    def test_readback_stdio_cannot_submit(self):
        calls=[{'jsonrpc':'2.0','id':1,'method':'tools/list','params':{}},{'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'submit_sync','arguments':{'candidate':self.candidate}}}]
        out=subprocess.run([sys.executable,str(ROOT/'scripts/research_memory_sync.py'),'--manifest',str(self.path),'--read-only'],input='\n'.join(json.dumps(x) for x in calls)+'\n',capture_output=True,text=True,encoding='utf-8',check=True)
        replies=[json.loads(line) for line in out.stdout.splitlines()]
        self.assertEqual([item['name'] for item in replies[0]['result']['tools']],['read_sync_receipt'])
        self.assertIn('error',replies[1]);self.assertFalse((self.root/'pending').exists())


if __name__=='__main__':unittest.main()
