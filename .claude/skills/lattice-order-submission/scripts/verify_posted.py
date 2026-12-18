"""Compare rows handed to the submitter sheet with what production now holds.

Read-only. Basic auth from LATTICE_ACCESS_KEY_ID / LATTICE_SECRET_ACCESS_KEY.

  python3 -I verify_posted.py PASTE_rows.tsv --columns aliases,lab,file_format,... \
      [--uuid-map out.json] [--skip-audits]

The paste file has no header; --columns names its columns in order, starting at
`aliases` (the tab's header minus #response, #response_time, uuid and any #skip).
Empty cells are not compared. Links (lab:alias values and /type/id/ paths) are
resolved to uuids on both sides, so list order and link style don't matter.
"""
import argparse, base64, json, os, re, sys, urllib.error, urllib.parse, urllib.request

BASE = 'https://api.data.lattice-data.org'
AUTH = base64.b64encode(
    f"{os.environ['LATTICE_ACCESS_KEY_ID']}:{os.environ['LATTICE_SECRET_ACCESS_KEY']}".encode()).decode()
_cache = {}


def get(path):
    req = urllib.request.Request(BASE + path, headers={'Authorization': 'Basic ' + AUTH,
                                                       'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {'_err': e.code}


def by_id(ref):
    """ref is a lab:alias, a /type/id/ path or a uuid; returns the object frame."""
    if ref not in _cache:
        path = ref if ref.startswith('/') else '/' + urllib.parse.quote(ref, safe='') + '/'
        _cache[ref] = get(path + '?frame=object')
    return _cache[ref]


LINK = re.compile(r'^(/[^/]+/[^/]+/|[a-z0-9-]+:[^\s]+)$')


def norm(v):
    """Turn a value into something comparable: links become uuids, lists are sorted."""
    if isinstance(v, list):
        out = [norm(x) for x in v]
        try:
            return sorted(out, key=lambda x: json.dumps(x, sort_keys=True))
        except TypeError:
            return out
    if isinstance(v, dict):
        return {k: norm(x) for k, x in v.items()}
    if isinstance(v, str) and LINK.match(v) and not v.startswith(('s3:', 'http')):
        o = by_id(v)
        return o.get('uuid', v)
    return v


def parse_cell(cell):
    cell = cell.lstrip("'")
    if cell in ('TRUE', 'FALSE'):
        return cell == 'TRUE'
    if cell[:1] in '[{':
        return json.loads(cell)
    if re.fullmatch(r'-?\d+', cell):
        return int(cell)
    return cell


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('paste')
    ap.add_argument('--columns', required=True)
    ap.add_argument('--uuid-map')
    ap.add_argument('--skip-audits', action='store_true')
    a = ap.parse_args()
    cols = a.columns.split(',')
    found, mism, audits, missing, audit_fail = {}, [], {}, [], []
    for n, line in enumerate(open(a.paste), 1):
        row = dict(zip(cols, line.rstrip('\n').split('\t')))
        alias = json.loads(row['aliases'])[0]
        o = by_id(alias)
        if '_err' in o:
            missing.append((alias, o['_err']))
            continue
        found[alias] = o['uuid']
        for k, cell in row.items():
            if k == 'aliases' or cell == '':
                continue
            exp = parse_cell(cell)
            got = o.get(k)
            if isinstance(got, (int, float)) and isinstance(exp, str):
                got = str(got)
            if norm(exp) != norm(got):
                mism.append((alias, k, exp, got))
        if not a.skip_audits:
            r = get('/' + o['uuid'] + '/?frame=audit')
            if '_err' in r:
                audit_fail.append((alias, r['_err']))
                continue
            for lvl, items in r.get('audit', {}).items():
                for it in items:
                    audits.setdefault((lvl, it.get('category')), []).append(alias)
    print(f'rows found {len(found)}, missing {len(missing)}, mismatches {len(mism)}')
    for m in missing[:20]:
        print('MISSING', *m)
    for m in mism[:40]:
        print('MISMATCH', *m)
    if a.skip_audits:
        print('audits: not checked (--skip-audits)')
    elif audit_fail:
        print(f'audits: check FAILED for {len(audit_fail)} objects, e.g. {audit_fail[0]}')
    elif not audits:
        print(f'audits: none on {len(found)} objects')
    for (lvl, cat), al in sorted(audits.items()):
        print(f'AUDIT {lvl} "{cat}" on {len(al)}, e.g. {al[0]}')
    if a.uuid_map:
        json.dump(found, open(a.uuid_map, 'w'), indent=1)
    sys.exit(1 if missing or mism else 0)


if __name__ == '__main__':
    main()
