"""Compare rows handed to the submitter sheet with what production now holds.

Read-only. Basic auth from LATTICE_ACCESS_KEY_ID / LATTICE_SECRET_ACCESS_KEY.

  python3 -I verify_posted.py PASTE_rows.tsv --columns aliases,lab,file_format,... \
      [--uuid-map out.json] [--skip-audits]

The paste file has no header; --columns names its columns in order. Use the
`columns (for verify_posted.py --columns)` line build_rows.py prints. For a new
object the list starts at `aliases`; for a "PATCH selected columns" correction it
starts with `uuid`, and objects are looked up by uuid. Columns that are blank or
start with # are ignored. Empty cells are not compared: the sheet never sends
them (functions/Sheet.js rowDataToJson skips ""), so they can't have set or
cleared anything. Links (lab:alias values and /type/id/ paths) are
resolved to uuids on both sides, so list order and link style don't matter.
"""
import argparse, base64, json, os, re, sys, urllib.error, urllib.parse, urllib.request

BASE = 'https://api.data.lattice-data.org'
AUTH = None
_cache = {}


def auth():
    global AUTH
    if AUTH is None:
        try:
            key, secret = os.environ['LATTICE_ACCESS_KEY_ID'], os.environ['LATTICE_SECRET_ACCESS_KEY']
        except KeyError as e:
            sys.exit(f'STOP: environment variable {e.args[0]} is not set')
        AUTH = base64.b64encode(f'{key}:{secret}'.encode()).decode()
    return AUTH


class SameHostRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects only within BASE, so the Authorization header never leaves it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new, base = urllib.parse.urlsplit(newurl), urllib.parse.urlsplit(BASE)
        if (new.scheme, new.netloc) != (base.scheme, base.netloc):
            sys.exit(f'STOP: {req.full_url} redirects to another host ({newurl}); not following')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(SameHostRedirect)


def get(path):
    req = urllib.request.Request(BASE + path, headers={'Authorization': 'Basic ' + auth(),
                                                       'Accept': 'application/json'})
    try:
        with _opener.open(req) as r:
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
        try:
            return json.loads(cell)
        except json.JSONDecodeError:
            return cell  # free text that happens to start with [ or {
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
    cols = [c.strip() for c in a.columns.split(',')]
    if 'aliases' in cols:
        keycol = 'aliases'
    elif 'uuid' in cols:
        keycol = 'uuid'
    else:
        sys.exit('STOP: --columns needs aliases (new objects) or uuid (PATCH)')
    found, mism, audits, missing, audit_fail = {}, [], {}, [], []
    handed, keys = 0, []
    with open(a.paste) as f:
        lines = [l.rstrip('\r\n') for l in f]
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        cells = line.split('\t')
        if len(cells) > len(cols):
            sys.exit(f'STOP: line {n} has {len(cells)} cells but --columns names {len(cols)}')
        row = {c: v for c, v in zip(cols, cells) if c and not c.startswith('#')}
        key = row.get(keycol, '').lstrip("'")
        if not key:
            sys.exit(f'STOP: line {n} has no {keycol}')
        try:
            alias = json.loads(key)[0] if keycol == 'aliases' else key
        except (json.JSONDecodeError, IndexError, TypeError):
            sys.exit(f'STOP: line {n}: aliases cell {key!r} is not a JSON list')
        handed += 1
        keys.append(alias)
        o = by_id(alias)
        if '_err' in o:
            missing.append((alias, o['_err']))
            continue
        found[alias] = o['uuid']
        for k, cell in row.items():
            if k in ('aliases', 'uuid'):
                continue
            if cell == '':
                continue
            exp = parse_cell(cell)
            got = o.get(k)
            # parse_cell turns all-digit cells into ints; a string field holding digits
            # (or a number stored as a string) must still compare equal.
            if isinstance(exp, int) and not isinstance(exp, bool) and isinstance(got, str):
                exp = cell.lstrip("'")  # the cell as written, so leading zeros survive
            elif isinstance(got, (int, float)) and not isinstance(got, bool) and isinstance(exp, str):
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
    if handed == 0:
        sys.exit(f'STOP: {a.paste} has no rows; nothing was checked')
    dups = sorted({k for k in keys if keys.count(k) > 1})
    print(f'rows handed over {handed}, found {len(found)}, missing {len(missing)}, '
          f'mismatches {len(mism)}')
    if dups:
        print(f'DUPLICATE rows for {len(dups)} key(s): {", ".join(dups[:10])}')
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
    sys.exit(1 if missing or mism or dups or audit_fail else 0)


if __name__ == '__main__':
    main()
