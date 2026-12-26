"""Synthetic-only negative controls for selective dialogue preservation.

All fixtures describe a fictional pencil color study. No real names, projects,
values, paths or configuration are used.
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Layout: tests/ sits beside scripts/. Also accept the flat layout where both
# files share one folder, so discovery works from either.
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / 'scripts'), str(HERE)]

from check_dialogue import check, main, sha  # noqa: E402


def fixture():
    docs = [('S1', 'peer_proposal', b'Pencil study option Q.\r\nDo not start.'),
            ('S2', 'review_text', b'Shade B is 4 mm wide.\nShade C is 2 mm wide.'),
            ('U', 'user_record_request', b'Save only.'),
            ('D', 'user_decision', b'Use shade B for the synthetic study.')]
    decisions = {'S1': 'proposed', 'S2': 'reported', 'U': 'record_only', 'D': 'proposed'}
    manifest = {'header': '# Synthetic pencil color study\n', 'sources': [], 'claims': []}
    raw = manifest['header'].encode()
    for key, role, body in docs:
        manifest['sources'].append(dict(id=key, role=role, locator='synthetic:' + key,
                                        version='1', sha256=sha(body), bytes=len(body)))
        manifest['claims'].append(dict(id=key, source=key, role=role, start=1, end=1,
                                       excerpt=body.decode().splitlines()[0],
                                       decision=decisions[key], verification='reported'))
        raw += f'BEGIN_SOURCE {key}\n````text\n'.encode() + body + f'\n````\nEND_SOURCE {key}\n'.encode()
    return manifest, raw


def bundle(data, prefix):
    manifest = json.dumps(data).encode()
    archive = prefix + b'BEGIN_CLAIMS\n' + json.dumps(data['claims']).encode() + b'\nEND_CLAIMS\n'
    return manifest, archive, sha(manifest)


class CheckTest(unittest.TestCase):
    def test_positive(self):
        self.assertEqual(check(*bundle(*fixture())), dict(sources=4, claims=4))

    def test_positive_approval_with_grant(self):
        d, t = fixture()
        d['claims'][-1].update(decision='approved', grant='Use shade B in the synthetic study only.')
        self.assertEqual(check(*bundle(d, t)), dict(sources=4, claims=4))

    def test_modified_publication(self):
        d, t = fixture()
        m, a, p = bundle(d, t)
        for old, new in [(b'\r\n', b'\n'),                  # byte fidelity: line ending
                         (b'Do not start.', b'Start now.'),  # byte fidelity: body text
                         (b'4 mm', b'5 mm'),
                         (b'END_SOURCE S2', b'END_SOURCE S1'),
                         (b'record_only', b'approved'),
                         (b'peer_proposal', b'review_text')]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                check(m, a.replace(old, new), p)
        with self.assertRaises(ValueError):
            check(m + b' ', a, p)

    def test_bad_pin(self):
        d, t = fixture()
        m, a, p = bundle(d, t)
        for pin in ['', '0' * 64, 'z' * 64, p.upper(), p[:-1], p + '0', p + '\n']:
            with self.subTest(pin=pin), self.assertRaises(ValueError):
                check(m, a, pin)

    def test_duplicate_manifest_key(self):
        d, t = fixture()
        _, a, _ = bundle(d, t)
        m = ('{"header": "# old\\n", ' + json.dumps(d)[1:]).encode()
        with self.assertRaises(ValueError):
            check(m, a, sha(m))

    def test_invalid_trusted_fields(self):
        cases = [('role', 'peer_proposal'), ('decision', 'approved'), ('decision', 'rejected'),
                 ('verification', 'independent'), ('start', 0), ('excerpt', 'Not in the source')]
        for field, value in cases:
            d, t = fixture()
            d['claims'][-1][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                check(*bundle(d, t))

    def test_json_bool_is_not_integer_span(self):
        # True == 1 in Python, so the type check is what must reject it.
        for field in ('start', 'end'):
            d, t = fixture()
            d['claims'][-1][field] = True
            with self.subTest(field=field), self.assertRaises(ValueError):
                check(*bundle(d, t))

    def test_source_coverage(self):
        d, t = fixture()
        d['claims'].pop()
        with self.assertRaises(ValueError):
            check(*bundle(d, t))

    def test_approval_without_authorization(self):
        for grant in [None, '', '   ']:
            d, t = fixture()
            claim = d['claims'][-1]
            claim['decision'] = 'approved'
            if grant is not None:
                claim['grant'] = grant
            with self.subTest(grant=grant), self.assertRaises(ValueError):
                check(*bundle(d, t))

    def test_approval_requires_user_decision_role(self):
        # Wrong role/sign: approval on a record request or peer source is refused.
        for index in (0, 2):  # S1 (peer_proposal), U (user_record_request)
            d, t = fixture()
            d['claims'][index].update(decision='approved', grant='Use shade B.')
            with self.subTest(index=index), self.assertRaises(ValueError):
                check(*bundle(d, t))


class CliTest(unittest.TestCase):
    def run_cli(self, manifest, archive, pin):
        with tempfile.TemporaryDirectory() as tmp:
            mp, ap = Path(tmp) / 'manifest.json', Path(tmp) / 'archive.bin'
            mp.write_bytes(manifest)
            ap.write_bytes(archive)
            argv = ['check_dialogue.py', '--manifest', str(mp), '--archive', str(ap), '--pin', pin]
            out, err = io.StringIO(), io.StringIO()
            code = 0
            with mock.patch.object(sys, 'argv', argv), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    main()
                except SystemExit as exc:
                    code = exc.code
            return code, out.getvalue(), err.getvalue(), tmp

    def test_cli_pass(self):
        m, a, p = bundle(*fixture())
        code, out, _, _ = self.run_cli(m, a, p)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {'status': 'PASS', 'sources': 4, 'claims': 4})

    def test_cli_bad_pin_generic_error(self):
        m, a, _ = bundle(*fixture())
        code, out, err, tmp = self.run_cli(m, a, '0' * 64)
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        self.assertEqual(err, 'REJECT: check scope, original bytes, evidence and decision bindings.\n')

    def test_cli_error_does_not_leak_payload_or_paths(self):
        d, t = fixture()
        m, a, p = bundle(d, t)
        bad = a.replace(b'Do not start.', b'Start now.')
        code, out, err, tmp = self.run_cli(m, bad, p)
        self.assertEqual(code, 1)
        self.assertEqual(err, 'REJECT: check scope, original bytes, evidence and decision bindings.\n')
        for leak in ('Start now.', 'Pencil study', 'synthetic:', tmp):
            self.assertNotIn(leak, err)
            self.assertNotIn(leak, out)


if __name__ == '__main__':
    unittest.main()
