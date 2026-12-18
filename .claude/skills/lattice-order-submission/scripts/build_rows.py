"""Build paste-ready submitter-sheet rows for the file tabs of one order.

Read-only: reads S3 through the aws CLI (profile biohub by default) and the
file_extract TSVs; never writes to production.

  python3 -I build_rows.py library|fastq|sets|matrix|mfs \
      --order-uri s3://czi-novogene/<lab-folder>/<order>/ --lab <lab> \
      --header header.txt -o out.tsv [--fastq-tsv X] [--h5-tsv X] [options]

--header is the tab's header row as the user pasted it (tab-separated, one line).
Rows are filled by column name in that order, from `aliases` on; #skip,
#response, #response_time and uuid are dropped. The paste cell is printed.

Inputs per subcommand:
  library  S3 only (resolved_run.txt per GroupID)
  fastq    --fastq-tsv (file_extract fastq output) + head-object checksums
  sets     --fastq-tsv
  matrix   --h5-tsv (file_extract h5 output) + head-object + star/Log.out;
           needs --genome-assembly and --reference
  mfs      --h5-tsv (matrix aliases only)

Any failed check stops the run (exit 1) without writing; cell counts of 150k+
are only warned about.

The vendor named in comments and descriptions comes from the bucket name
(novogene / psomagen) unless --vendor is given; any other bucket needs --vendor.
"""
import argparse, csv, json, re, subprocess, sys, tempfile, os
from collections import OrderedDict

ORDER_RE = re.compile(r'^s3://([^/]+)/(.+?)/?$')


def die(msg):
    print('STOP:', msg, file=sys.stderr)
    sys.exit(1)


def aws(args, profile):
    r = subprocess.run(['aws', *args, '--profile', profile], capture_output=True, text=True)
    if r.returncode:
        die(f'aws {" ".join(args[:3])} failed: {r.stderr.strip()[:300]}')
    return r.stdout


class Order:
    def __init__(self, uri, profile):
        m = ORDER_RE.match(uri)
        if not m:
            die(f'bad --order-uri {uri}')
        self.bucket, self.prefix, self.profile = m.group(1), m.group(2).rstrip('/') + '/', profile
        self.order = self.prefix.rstrip('/').split('/')[-1]
        out = aws(['s3', 'ls', '--recursive', f's3://{self.bucket}/{self.prefix}'], profile)
        self.keys = {}
        for line in out.splitlines():
            p = line.split(None, 3)
            if len(p) == 4:
                self.keys[p[3]] = int(p[2])
        self._runs = None

    def runs(self):
        """GroupID -> {run, key, fields} from processed/starsolo/<Run>/star/resolved_run.txt.

        Every folder under <GroupID>/processed/starsolo/ counts as a run, with or
        without a resolved_run.txt, so a second run can't hide behind a missing file.
        """
        if self._runs is None:
            folders, found = {}, {}
            for k in self.keys:
                rel = k[len(self.prefix):].split('/')
                if len(rel) >= 5 and rel[1:3] == ['processed', 'starsolo']:
                    folders.setdefault(rel[0], set()).add(rel[3])
                    if rel[4:] == ['star', 'resolved_run.txt']:
                        found[rel[0]] = (rel[3], k)
            multi = {g: sorted(v) for g, v in folders.items() if len(v) > 1}
            if multi:
                die(f'more than one STARsolo run folder: {multi}')
            norun = sorted(g for g in folders if g not in found)
            if norun:
                die(f'STARsolo run folder without star/resolved_run.txt for {norun}')
            self._runs = {}
            for g, (run, k) in sorted(found.items()):
                f = parse_resolved_run(self.get_text(k))
                if not f['r1'] or len(f['r1']) != len(f['r2']):
                    die(f"{k}: r1_files {f['r1']} and r2_files {f['r2']} don't pair up")
                self._runs[g] = {'run': run, 'key': k, **f}
        return self._runs

    def get_text(self, key, nbytes=None):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, 'x')
            args = ['s3api', 'get-object', '--bucket', self.bucket, '--key', key]
            if nbytes:
                args += ['--range', f'bytes=0-{nbytes - 1}']
            aws(args + [out], self.profile)
            return open(out, errors='replace').read()

    def head(self, key):
        out = aws(['s3api', 'head-object', '--bucket', self.bucket, '--key', key,
                   '--checksum-mode', 'ENABLED', '--query',
                   '[ContentLength,ChecksumCRC64NVME,ChecksumType]', '--output', 'text'], self.profile)
        size, crc, typ = out.split()
        if crc == 'None':
            die(f'{key}: no stored CRC64NVME')
        if typ != 'FULL_OBJECT':
            die(f'{key}: checksum type {typ}, expected FULL_OBJECT')
        return int(size), crc


def parse_resolved_run(text):
    """key=value lines, read the way lattice-tools file_extract reads them.

    Names and values are stripped; r1_files / r2_files become lists 'r1' / 'r2' of
    FASTQ basenames (comma- or space-separated; a path is cut to its basename),
    which is what FASTQ aliases are built from. A run that pooled FASTQs from
    sibling orders lists several files per read.
    """
    f = {}
    for line in text.splitlines():
        if '=' in line:
            name, value = line.split('=', 1)
            f[name.strip()] = value.strip()
    for read in ('r1', 'r2'):
        f[read] = [e.rsplit('/', 1)[-1] for e in f.get(f'{read}_files', '').replace(',', ' ').split()
                   if e.rsplit('/', 1)[-1]]
    return f


def key_of(order, s3_uri):
    pre = f's3://{order.bucket}/'
    if not s3_uri.startswith(pre):
        die(f'{s3_uri} is not in bucket {order.bucket}')
    return s3_uri[len(pre):]


def group_of(order, s3_uri):
    key = key_of(order, s3_uri)
    if not key.startswith(order.prefix):
        die(f'{s3_uri} is not under the order prefix s3://{order.bucket}/{order.prefix}')
    return key[len(order.prefix):].split('/')[0]


def sheet_cell(v):
    """Sheets reads a leading + or = as a formula; the apostrophe keeps it text."""
    return "'" + v if v[:1] in '+=' else v


def read_tsv(path, what):
    if not path:
        die(f'--{what} is required for this subcommand')
    with open(path, newline='') as f:
        return list(csv.DictReader(f, delimiter='\t'))


def vendor_of(a, order):
    if a.vendor:
        return a.vendor
    for k, v in (('novogene', 'Novogene'), ('psomagen', 'Psomagen')):
        if k in order.bucket.lower():
            return v
    die(f'cannot tell the vendor from bucket {order.bucket}; pass --vendor')


def run_barcode(filename):
    m = re.match(r'^(\d+)-.+?_GEX-(Z\d+)-', filename)
    return (m.group(1), m.group(2)) if m else (None, None)


# ---------------------------------------------------------------- builders

def groups(order):
    """GroupIDs on S3: first folders below the order, minus the order-wide STARSolo/ reports."""
    return sorted({k[len(order.prefix):].split('/')[0] for k in order.keys
                   if k.startswith(order.prefix) and '/' in k[len(order.prefix):]} - {'STARSolo'})


def check_starsolo_input(a, order, g, read, x, what):
    """The FASTQ must be the one STARsolo read for GroupID g, from the folder it read."""
    r = order.runs().get(g)
    if not r:
        if not a.allow_missing_run:
            die(f'{what}: GroupID {g} has no STARsolo run, so the files STARsolo read cannot be '
                'checked; pass --allow-missing-run to build it anyway')
        print(f'WARN {what}: GroupID {g} has no STARsolo run; files not cross-checked', file=sys.stderr)
        return
    want = r['r1' if read == 'R1' else 'r2']
    if x['filename'] not in want:
        die(f"{what}: {read} is {x['filename']}, but STARsolo read {', '.join(want)} as {read}")
    lib = r.get('library_id')
    rel = key_of(order, x['s3_uri'])[len(order.prefix):].split('/')
    if lib in ('raw', 'trimmed'):
        if rel[1:2] != [lib]:
            die(f"{what}: {x['s3_uri']} is not in {g}/{lib}/, the folder STARsolo read")
        return
    # No usable library_id: only safe if the file name exists in one folder of the GroupID.
    twins = sorted(k for k in order.keys if k.startswith(f'{order.prefix}{g}/')
                   and k.rsplit('/', 1)[-1] == x['filename'] and '/processed/' not in k)
    if len(twins) > 1:
        die(f"{what}: resolved_run.txt has library_id {lib!r}, and {x['filename']} exists in "
            f'{len(twins)} folders ({", ".join(twins)}), so which one STARsolo read is unknown')
    print(f"WARN {what}: resolved_run.txt has library_id {lib!r}; folder not checked "
          '(the file name is unique within the GroupID)', file=sys.stderr)


def build_library(a, order):
    runs = order.runs()
    if not runs:
        die('no STARsolo resolved_run.txt found under the order')
    skipped = [g for g in groups(order) if g not in runs]
    if skipped:
        print(f'WARN no library row for {len(skipped)} GroupID(s) without a STARsolo run: '
              f'{", ".join(skipped)}', file=sys.stderr)
    rows = []
    for g, r in runs.items():
        if len(r['r1']) > 1:
            print(f"WARN {g}: STARsolo pooled {len(r['r1'])} FASTQ pairs; run/barcode in the comment "
                  'come from the first', file=sys.stderr)
        run, bc = run_barcode(r['r1'][0])
        com = f'{vendor_of(a, order)} order {order.order}' + (f'; Ultima run {run}, barcode {bc}' if run else '')
        rows.append({
            'aliases': [a.library_alias.format(lab=a.lab, sample=g)],
            'lab': f'/labs/{a.lab}/',
            'samples': [a.tissue_alias.format(lab=a.lab, sample=g)],
            'library_cardinality': 'single',
            'feature_types': ['Gene Expression'],
            'CRO_group_identifier': g,
            'library_construction_technology': f'/controlled_terms/{a.technology}/',
            'submitter_comment': com,
            'description': f"{a.technology_label} gene expression library from sample {g}",
        })
    return rows


def build_fastq(a, order):
    fq = read_tsv(a.fastq_tsv, 'fastq-tsv')
    rows = []
    for x in fq:
        if x.get('metadata_error'):
            die(f"{x['filename']}: metadata_error {x['metadata_error']}")
        if not x.get('read_count'):
            die(f"{x['filename']}: no read_count")
        if x.get('read') not in ('R1', 'R2'):
            die(f"{x['filename']}: read {x.get('read')!r}, expected R1 or R2")
        g = group_of(order, x['s3_uri'])
        check_starsolo_input(a, order, g, x['read'], x, x['filename'])
        size, crc = order.head(key_of(order, x['s3_uri']))
        if str(size) != x['size_bytes']:
            die(f"{x['filename']}: size {x['size_bytes']} in TSV, {size} on S3")
        rows.append({
            'aliases': [f"{a.lab}:{x['filename']}"],
            'lab': f'/labs/{a.lab}/',
            'file_format': 'fastq',
            'file_size': size,
            's3_uri': x['s3_uri'],
            'crc64nvme_base64': sheet_cell(crc),
            'no_file_available': 'FALSE',
            'status': 'current',
            'read_count': x['read_count'],
        })
    check_pairs(fq)
    return rows


def check_pairs(fq):
    sets = OrderedDict()
    for x in fq:
        d = sets.setdefault(x['set_alias'], {})
        if x['read'] in d:
            die(f"{x['set_alias']}: two {x['read']} files ({d[x['read']]['filename']}, {x['filename']}); "
                'one set takes one R1 and one R2')
        d[x['read']] = x
    for s, d in sets.items():
        if set(d) != {'R1', 'R2'}:
            die(f'{s}: reads {sorted(d)}, expected R1 and R2')
        if d['R1']['read_count'] != d['R2']['read_count']:
            die(f"{s}: R1 has {d['R1']['read_count']} reads, R2 {d['R2']['read_count']}")
    return sets


def build_sets(a, order):
    fq = read_tsv(a.fastq_tsv, 'fastq-tsv')
    rows = []
    for alias, d in check_pairs(fq).items():
        g = group_of(order, d['R1']['s3_uri'])
        if g != group_of(order, d['R2']['s3_uri']):
            die(f'{alias}: R1 and R2 are in different GroupIDs')
        for read in ('R1', 'R2'):
            check_starsolo_input(a, order, g, read, d[read], alias)
        r = order.runs().get(g)
        if r and r['r2'][r['r1'].index(d['R1']['filename'])] != d['R2']['filename']:
            die(f"{alias}: STARsolo paired {d['R1']['filename']} with "
                f"{r['r2'][r['r1'].index(d['R1']['filename'])]}, not {d['R2']['filename']}")
        trimmed = '/trimmed/' in d['R1']['s3_uri']
        run, _ = run_barcode(d['R1']['filename'])
        if a.set_comment is not None:
            com = a.set_comment.format(run=run or '')
        elif trimmed:
            com = ('Trimmed FASTQs produced by the Biohub STARsolo pipeline from the Ultima uCRAM '
                   f'delivery (run {run}); uCRAMs not registered.')
        else:
            com = ''
        rows.append({
            'aliases': [alias if ':' in alias else f'{a.lab}:{alias}'],
            'lab': f'/labs/{a.lab}/',
            'library': a.library_alias.format(lab=a.lab, sample=g),
            'run_cardinality': 'paired-end',
            'status': 'current',
            'submitter_comment': com,
            'CRO_order': order.order,
            'is_pilot_order': 'TRUE' if a.pilot == 'true' else 'FALSE',
            'read1': f"{a.lab}:{d['R1']['filename']}",
            'read2': f"{a.lab}:{d['R2']['filename']}",
            'sequencing_platform': a.platform,
        })
    return rows


def build_matrix(a, order):
    if not a.genome_assembly or not a.reference:
        die('matrix needs --genome-assembly and --reference')
    h5 = read_tsv(a.h5_tsv, 'h5-tsv')
    runs = order.runs()
    rows = []
    for x in h5:
        for col in ('md5_error', 'h5_error'):
            if x.get(col):
                die(f"{x['sample']}: {col} {x[col]}")
        if x.get('pipeline', 'starsolo') != 'starsolo':
            die(f"{x['sample']}: pipeline {x['pipeline']}, STARsolo only")
        g = group_of(order, x['s3_uri'])
        r = runs.get(g) or die(f'{g}: no resolved_run.txt')
        want = f"{order.prefix}{g}/processed/starsolo/{r['run']}/h5/filtered_feature_bc_matrix.h5"
        if key_of(order, x['s3_uri']) != want:
            die(f"{g}: matrix {x['s3_uri']} is not the STARsolo filtered matrix of run {r['run']} "
                f'(expected s3://{order.bucket}/{want})')
        exp = [f'{a.lab}:{n}' for n in r['r1'] + r['r2']]
        try:
            got = json.loads(x['derived_from'])
        except (json.JSONDecodeError, TypeError):
            die(f"{g}: derived_from {x.get('derived_from')!r} is not a JSON list")
        if not isinstance(got, list) or sorted(got) != sorted(exp):
            die(f'{g}: derived_from {x["derived_from"]} != resolved_run {exp}')
        if len(r['r1']) > 1:
            print(f"WARN {g}: STARsolo pooled {len(r['r1'])} FASTQ pairs; derived_from lists all "
                  f'{len(exp)}, and any from another order must already be on production', file=sys.stderr)
        key = key_of(order, x['s3_uri'])
        size, crc = order.head(key)
        if str(size) != x['size_bytes']:
            die(f'{g}: size {x["size_bytes"]} in TSV, {size} on S3')
        log = key.rsplit('/h5/', 1)[0] + '/star/Log.out'
        version = ''
        if log in order.keys:
            first = (order.get_text(log, 4096).splitlines() or [''])[0]
            m = re.match(r'STAR version=(\S+)', first)
            version = m.group(1) if m else ''
        if not version:
            print(f'WARN {g}: no STAR version in {log}; software_version left blank', file=sys.stderr)
        if not re.fullmatch(r'\d+', x.get('observation_count') or ''):
            die(f"{g}: observation_count {x.get('observation_count')!r} is not a number")
        if int(x['observation_count']) >= 150000:
            print(f"WARN {g}: {x['observation_count']} cells (150k+)", file=sys.stderr)
        rows.append({
            'aliases': [a.matrix_alias.format(lab=a.lab, sample=g)],
            'lab': f'/labs/{a.lab}/',
            'file_format': 'h5',
            'software': 'STARsolo',
            'genome_assembly': a.genome_assembly,
            'is_multiplexed': 'FALSE',
            'samples': [a.tissue_alias.format(lab=a.lab, sample=g)],
            'file_size': size,
            's3_uri': x['s3_uri'],
            'crc64nvme_base64': sheet_cell(crc),
            'derived_from': got,
            'observation_count': x['observation_count'],
            'feature_counts': json.loads(x['feature_counts']),
            'md5sum': x['md5sum'],
            'description': (f"STARsolo filtered gene expression matrix from the Biohub pipeline "
                            f"(run {r['run']}, assay {r.get('assay', '')}). Reference: {a.reference}"),
            'software_version': version,
        })
    return rows


def build_mfs(a, order):
    h5 = read_tsv(a.h5_tsv, 'h5-tsv')
    al = [a.matrix_alias.format(lab=a.lab, sample=group_of(order, x['s3_uri'])) for x in h5]
    desc = a.mfs_description or (f'STARsolo filtered gene expression matrices for {vendor_of(a, order)} order '
                                 f'{order.order} ({len(al)} samples).')
    return [{'aliases': [a.mfs_alias.format(lab=a.lab, order=order.order)], 'lab': f'/labs/{a.lab}/',
             'description': desc, 'raw_matrix_files': al}]


# ---------------------------------------------------------------- output

def col_letter(i):
    s = ''
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def fmt(v):
    s = json.dumps(v) if isinstance(v, (list, dict)) else str(v)
    if any(c in s for c in '\t\r\n'):
        die(f'a value holds a tab or line break, which would break the row: {s[:80]!r}')
    return s


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('kind', choices=['library', 'fastq', 'sets', 'matrix', 'mfs'])
    ap.add_argument('--order-uri', required=True)
    ap.add_argument('--lab', required=True)
    ap.add_argument('--header', required=True, help="file holding the tab's header row")
    ap.add_argument('-o', '--output', required=True)
    ap.add_argument('--fastq-tsv')
    ap.add_argument('--h5-tsv')
    ap.add_argument('--profile', default='biohub')
    ap.add_argument('--tissue-alias', default='{lab}:{sample}')
    ap.add_argument('--library-alias', default='{lab}:{sample}_GEX')
    ap.add_argument('--matrix-alias', default='{lab}:{sample}_GEX_starsolo_filtered_feature_bc_matrix.h5')
    ap.add_argument('--mfs-alias', default='{lab}:{order}_mfs')
    ap.add_argument('--mfs-description')
    ap.add_argument('--technology', default='EFO:0022604')
    ap.add_argument('--technology-label', default="10x 3' v4")
    ap.add_argument('--platform', default='Ultima Genomics UG 100')
    ap.add_argument('--pilot', choices=['true', 'false'], default='false')
    ap.add_argument('--set-comment', help='template, {run} available; default depends on trimmed/raw')
    ap.add_argument('--allow-missing-run', action='store_true',
                    help='sets: build a set whose GroupID has no STARsolo run (files not cross-checked)')
    ap.add_argument('--vendor', help='vendor name for comments/descriptions; default from the bucket name')
    ap.add_argument('--genome-assembly')
    ap.add_argument('--reference', help='text after "Reference: " in the matrix description')
    a = ap.parse_args()

    with open(a.header) as f:
        header = [h.strip() for h in f.read().rstrip('\r\n').split('\t')]
    if 'aliases' not in header:
        die('header has no aliases column')
    start = header.index('aliases')
    if 'uuid' not in header[:start]:
        die('the header has no uuid column before aliases; save the whole header row from '
            'column A (#response, #response_time, uuid, aliases, ...), so the paste cell is right')
    # Every column from aliases on stays, so the pasted block lines up with the tab;
    # columns the script doesn't fill (blank, #note, ...) are written empty.
    cols = [h for h in header[start:]]
    while cols and not cols[-1]:
        cols.pop()

    order = Order(a.order_uri, a.profile)
    rows = globals()['build_' + a.kind](a, order)
    made = {k for r in rows for k in r}
    seen = {}
    for r in rows:
        al = r['aliases'][0]
        seen[al] = seen.get(al, 0) + 1
    dup = sorted(al for al, n in seen.items() if n > 1)
    if dup:
        die(f'duplicate aliases: {dup}')
    unknown = made - set(cols)
    if unknown:
        die(f'the tab has no column for {sorted(unknown)}; check the header')
    lines = ['\t'.join(fmt(r.get(c, '')) for c in cols) + '\n' for r in rows]  # may STOP: before writing
    with open(a.output, 'w') as f:
        f.writelines(lines)
    apos = [r['aliases'][0] for r in rows if str(r.get('crc64nvme_base64', ''))[:1] == "'"]
    print(f'{a.kind}: {len(rows)} rows -> {a.output}; paste at {col_letter(start)}2')
    print(f'filled: {", ".join(c for c in cols if c in made)}')
    print(f'columns (for verify_posted.py --columns): {",".join(cols)}')
    if apos:
        print(f'apostrophe added to checksum of {len(apos)}: {", ".join(apos)}')


if __name__ == '__main__':
    main()
