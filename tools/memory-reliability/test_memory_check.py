import tempfile
import unittest
from unittest import mock
from pathlib import Path
from memory_check import analyze
import memory_check

class CheckTest(unittest.TestCase):
    def test_positive_and_negative(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'README.md').write_text('[[正文]] [[不存在]]','utf-8')
            (root/'正文.md').write_text('---\ntitle: 正文\npermalink: same\nclaim_id: a\nvalidity: current\nscope: exact\nsupersedes: b\nsource_path: README.md\nsource_sha256: "'+('0'*64)+'"\n---\n正常正文','utf-8')
            (root/'空.md').write_text('---\npermalink: same\nclaim_id: b\nvalidity: current\nscope: exact\nsupersedes: a\n---\n','utf-8')
            report,_=analyze(root,readme_limit=1); c=report['counts']
            for key,n in [('empty_body',1),('duplicate_permalink',1),('unresolved_link',1),('readme_long',1),('stale_source',1),('superseded_still_current',2),('supersession_cycle',1)]:
                self.assertEqual(c[key],n,key)
            self.assertEqual(report['notes'],3)
            self.assertEqual(c['no_internal_inbound'],1)
    def test_partial_or_withdrawn_replacement(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'old.md').write_text('---\nclaim_id: old\nvalidity: current\nscope: scope-a\n---\nold','utf-8')
            (root/'new.md').write_text('---\nclaim_id: new\nvalidity: current\nscope: scope-b\nsupersedes: old\n---\nnew','utf-8')
            (root/'withdrawn.md').write_text('---\nclaim_id: withdrawn\nvalidity: withdrawn\nscope: scope-a\nsupersedes: old\n---\nwithdrawn','utf-8')
            report,_=analyze(root); self.assertNotIn('superseded_still_current',report['counts']); self.assertEqual(report['counts']['supersession_applicability_unverified'],2)
    def test_missing_root(self):
        with tempfile.TemporaryDirectory() as temp:
            report,_=analyze(Path(temp)/'missing'); self.assertEqual(report['scan_status'],'NOT_VERIFIED')
    def test_no_yaml_and_no_mcp(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); (root/'plain.md').write_text('plain',encoding='utf-8')
            with mock.patch.object(memory_check,'yaml',None): report,_=analyze(root); self.assertEqual(report['scan_status'],'NOT_VERIFIED')
            self.assertEqual(memory_check.mcp_readback({},'projects/example',None,None,[])['status'],'NOT_VERIFIED')

if __name__=='__main__': unittest.main()
