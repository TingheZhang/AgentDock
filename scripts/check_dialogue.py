"""Offline, byte-exact validation of selected research evidence against a trusted pin."""
import argparse
import hashlib
import hmac
import json
import re
from pathlib import Path


def require(value, reason):
    if not value:
        raise ValueError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def unique(fields):
    result = {}
    for name, value in fields:
        require(name not in result, 'duplicate field')
        result[name] = value
    return result


def check(manifest, archive, pin):
    require(re.fullmatch('[0-9a-f]{64}', pin) and hmac.compare_digest(sha(manifest), pin), 'untrusted manifest')
    doc = json.loads(manifest.decode('utf-8'), object_pairs_hook=unique)
    require(set(doc) == {'header', 'sources', 'claims'}, 'unexpected manifest fields')
    require(isinstance(doc['header'], str) and doc['header'].endswith('\n'), 'missing header')
    require(isinstance(doc['sources'], list) and doc['sources'] and isinstance(doc['claims'], list) and doc['claims'], 'empty records')
    pos = 0
    def take(expected):
        nonlocal pos
        require(archive.startswith(expected, pos), 'unexpected archive framing or attribution')
        pos += len(expected)
    take(doc['header'].encode('utf-8'))
    sources = {}
    for source in doc['sources']:
        require(set(source) == {'id','role','locator','version','sha256','bytes'}, 'invalid source fields')
        sid = source['id']
        require(re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', sid) and sid not in sources, 'duplicate or invalid source ID')
        require(all(isinstance(source[k], str) and source[k].strip() for k in ('role','locator','version')), 'missing provenance')
        size = source['bytes']
        require(type(size) is int and size > 0, 'invalid size')
        take(f'BEGIN_SOURCE {sid}\n````text\n'.encode())
        raw = archive[pos:pos + size]
        require(len(raw)==size and sha(raw)==source['sha256'], 'source bytes changed')
        body = raw.decode('utf-8-sig')
        require(body.strip() and '\x00' not in body and not re.search(r'(?m)^ {0,3}`{4,}', body), 'empty or conflicting source fence')
        sources[sid] = (source['role'], body.splitlines())
        pos += size
        take(f'\n````\nEND_SOURCE {sid}\n'.encode())
    take(b'BEGIN_CLAIMS\n')
    line, separator, tail = archive[pos:].partition(b'\n')
    require(separator and tail == b'END_CLAIMS\n', 'missing or duplicate claim boundary')
    claims = json.loads(line.decode('utf-8'), object_pairs_hook=unique)
    require(claims == doc['claims'] and isinstance(claims, list), 'claim differs from trusted review')
    ids, covered = set(), set()
    for c in claims:
        keys = {'id','source','role','start','end','excerpt','decision','verification'}
        require(keys <= set(c) <= keys | {'grant','evidence'}, 'unexpected claim fields')
        require(isinstance(c['id'],str) and c['id'].strip() and c['id'] not in ids, 'duplicate or missing claim')
        ids.add(c['id'])
        require(c['source'] in sources, 'unbound claim')
        covered.add(c['source'])
        role, lines = sources[c['source']]
        require(c['role'] == role, 'role mismatch')
        start, end = c['start'], c['end']
        require(type(start) is int and type(end) is int and 1 <= start <= end <= len(lines), 'invalid source span')
        require(c['excerpt'].strip() and '\n'.join(lines[start-1:end]) == c['excerpt'], 'excerpt mismatch')
        require(c['decision'] in ('proposed','qualified','deferred_advice','reported','record_only','unknown','approved','rejected'), 'invalid decision')
        require(c['verification'] in ('reported','source_only','independent','unknown'), 'invalid evidence level')
        if c['decision'] in ('approved','rejected'):
            require(role == 'user_decision' and isinstance(c.get('grant'), str) and c['grant'].strip(), 'decision lacks scoped grant')
        if c['verification'] == 'independent':
            require(isinstance(c.get('evidence'),str) and c['evidence'].strip(), 'missing independent reference')
    require(covered == set(sources), 'unmapped source')
    return {'sources':len(sources), 'claims':len(ids)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--pin', required=True)
    args = parser.parse_args()
    try:
        result = check(args.manifest.read_bytes(), args.archive.read_bytes(), args.pin)
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        parser.exit(1, 'REJECT: check scope, original bytes, evidence and decision bindings.\n')
    print(json.dumps({'status':'PASS', **result}))


if __name__ == '__main__':
    main()
