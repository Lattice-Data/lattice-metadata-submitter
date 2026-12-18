---
name: lattice-order-submission
description: Submit a BCP sequencing order (Novogene NVUS..., Psomagen AN...) to the Lattice production portal through the lattice-metadata-submitter Google Sheet - donors, tissues, libraries, FASTQs, sequence file sets, STARsolo matrices and the matrix file set - by preparing paste-ready rows from S3 and the lab's metadata, then verifying production after each POST. Use this whenever the user wants to submit, register, continue, finish or check an order on Lattice / DB2, asks for rows for a submitter tab, pastes a tab's header row, says "posted, check production", or asks what is on S3 or on production for a lab or order, even if they don't say "submission".
---

# Lattice order submission

Take one sequencing order from "files on S3 plus a lab metadata sheet" to "fully
registered on https://api.data.lattice-data.org with no ERROR audits".

This runbook was written after four orders (Gillis NVUS2024101701-36 and -52,
Marlow NVUS2024101701-15 and -55), all Novogene / Ultima deliveries. A Psomagen
order has not been done yet: expect differences in bucket, folder layout and file
names, and check each step against what is on S3. It is young: when an order doesn't fit what is written here,
say so and ask rather than force it, and propose a fix to this file at the end.

## Who does what

- **The user pastes, validates and POSTs** in the sheet. You never write to
  production. The sheet is the review step, and a wrong bulk POST is expensive to undo.
- **You prepare rows and check production** (read-only GETs with the
  `LATTICE_ACCESS_KEY_ID` / `LATTICE_SECRET_ACCESS_KEY` environment variables as
  basic auth; never print them).
- **One tab at a time.** Give the rows for one object type, wait for "posted",
  verify, then move on. Later tabs link to earlier objects, so an unverified step
  poisons everything after it. Don't hurry the user along.
- Large reads (md5 of many matrices, order-wide listings of hundreds of
  libraries) cost real time: say what you'd run and roughly how big it is, and wait
  for a yes. No subagents without asking.

## Standing decisions

These were made by the user. Don't reopen them; do mention when an order makes one awkward.

| Decision | Why |
|---|---|
| FASTQs only for Ultima uCRAM deliveries; uCRAMs and trimmed CRAMs are not registered | uCRAMs are not going to SRA |
| Register the FASTQs STARsolo actually read (`trimmed/` if it exists, else `raw/`) as ordinary paired-end sets | The matrix's `derived_from` must point at real inputs |
| STARsolo matrices only, never Cell Ranger, even when both exist | Lab-wide consistency |
| The matrix is `filtered_feature_bc_matrix.h5`; include md5 | |
| `software_version` only from an official record on S3, never typed from memory | It has to be repeatable |
| One matrix_file_set per order | |
| Never change existing aliases, `sample_name` or `CRO_group_identifier` to tidy a typo unless asked | Other objects and the lab's own records reference them |
| Don't propose creating a lab; check `/labs/<lab>/` first | Labs usually exist already |
| One donor per animal. A pooled sample ("pool of 6 animals") gets one donor per animal, and its tissue lists all of them in `donors` | The donor count must match the real number of animals |

## Nothing from the lab's sheet gets dropped

The database should end up holding everything the lab told us, including what has
no field of its own. If the sheet says the crab was black and there is no colour
field, that fact still goes in. The lab's sheet may not survive; the database record
is what people will read later.

Before building donor, tissue and library rows, map **every column** of the lab's
sheet (and any free-text notes, merged header comments or side tables) and show the
user the mapping as a table:

| Lab column | Goes to | How |
|---|---|---|
| has a matching field | that field | converted to the field's format or ontology term |
| no matching field | `description` or `submitter_comment` of the object it describes | as `label: value`, original wording kept |
| genuinely not about the sample (internal tracking, empty) | nowhere | listed, with the reason, for the user to confirm |

- Put a fact on the object it describes: animal facts on the donor, dissection and
  handling on the tissue, prep and sequencing details on the library.
- `description` is for what the thing is; `submitter_comment` is for extra facts and
  provenance. Join several with `; ` and keep the lab's own labels so the text can
  be parsed back out later.
- When a value was converted to an ontology term and the original wording says more
  than the term does ("late juvenile, ~3 cm" became a stage term), keep the original
  wording in the comment as well.
- Nothing is left out silently. The third row of the table is the only way a column
  is dropped, and the user sees it.
- Pools are covered in their own section below.
- If the same kind of unplaced fact recurs across samples or orders (colour, weight,
  collection site), say so: it may deserve a real field, which is a DB2 Story.
- After the POST, the field-by-field check covers these free-text cells too.

## Pooled samples

A pooled sample is one tissue made from several animals. The database records one
donor per animal, and the tissue's `donors` lists all of them. A single donor for
the whole pool is wrong, even if its description says "pool of 8 animals". That was
the first draft for -55, and the user corrected it.

1. **Spot pools while mapping the lab sheet.** Look at `donor_id`, tissue and
   free-text columns for "pool", "pooled", "embryos", "animals", or a count. Also
   look for one donor_id shared by several samples whose tissue says "whole".
2. **You need an exact count for every pool.** If the sheet gives a number, use it.
   If it gives a range ("6-8 animals"), nothing at all ("whole embryos, pooled"), or
   the sheet and an older production record disagree, stop. Don't guess and don't
   round. Tell the user which samples are affected.
3. **Build the donors.** Each pool of n gets n donors. The alias is
   `<lab>:donor-<pool id>_<k>` and the `cxg_donor_id` is `<pool id>_<k>`, for k = 1..n.
   - `description`: `<species>, animal k of n in pool <pool id>, <stage>`
   - `submitter_comment` (mapped lab facts follow, as `label: value`):
     `lab donor_id (pool): <pool id>; animal k of n; individual id assigned at submission, not by the lab; tissue: ...; development_stage: ...; sex: ...`
   - Show the user the ids before building rows. They approved this naming for -55.
4. **Build the tissue.** Its `donors` lists all n aliases. The tissue alias and
   `sample_name` follow the lab's existing pattern as usual. Check after the POST
   that every tissue lists exactly the right donors.
5. **Check the lab's earlier orders.** Look at their donors on production. If a
   donor stands for a whole pool, tell the user, but don't fix it inside this order.
   Fixing it means adding donors, PATCHing the tissue's complete `donors` list, and
   deciding what to do with the old pooled donor. That is a separate job, and it
   starts only when the user says so.

### Labs that number their animals (MBL Keck facility)

The Gillis lab and the other species the MBL Keck facility submits (Xenopus,
Octopus, Patiria, Biomphalaria, Parhyale, Euprymna; their metadata sheets share
one template) number every organism. The facility confirmed the scheme in
December 2026:

- `donor_id` is `<Sp>_<stage>_<numbers>`: `Le_S18_1-8` is Leucoraja erinacea,
  stage 18, organisms #1 to #8 pooled into one cell/nuclei prep (8 animals);
  `Xt_TNF62_1` is one organism. An inclusive range is an exact count, so no need to ask.
- Numbers are unique per species **and stage**, across all orders. The same
  donor_id in another order is the same animals, so look for the donors on
  production first and reuse them; never create a second set.
- Samples that share a donor_id are libraries from the same prep of the same
  pool. Each sample is still its own tissue, listing the same donors.
- `sample_name` carries only the last organism number: `LeS188W1` = Le, S18, pool
  ending at #8, whole organism (W), replicate 1.
- If the donor_id and the free-text description disagree on numbers, **the donor_id
  is right** (some early pools were renumbered after the descriptions were written).
  Use the corrected description and say in `submitter_comment` that it was
  corrected by the lab.

For these labs, use the lab's own organism numbers instead of `<pool id>_<k>`:
alias `<lab>:donor-<Sp>_<stage>_<n>`, `cxg_donor_id` `<Sp>_<stage>_<n>` (this
matches -36's single hatchlings `donor-Le_H_1`). The submitter_comment then says
`lab donor_id (pool): <pool id>; organism #n of pool <pool id> (k of N)`, with no
"id assigned at submission".

### Gillis lab conventions (from -36 and -52)

Reuse these for the next Gillis order instead of choosing again:

| Lab value | Field | Value |
|---|---|---|
| organism Leucoraja erinacea | donor `taxa` | NCBITaxon:7782 |
| sex `na` | donor `sex` | unspecified (`sex: na` in submitter_comment) |
| Whole organism | tissue `sample_terms` | UBERON:0000468 |
| Pharyngealarch | | UBERON:0002539 pharyngeal arch |
| Jaw | | UBERON:0011595 jaw region (user's choice over jaw skeleton) |
| Gillarch | | UBERON:0008896 post-hyoid pharyngeal arch ("gill arch" is its exact synonym) |
| Pecfin | | UBERON:0000151 pectoral fin |
| Gill (hatchling) | | UBERON:0011150 pharyngeal arch derived gill |
| Olfactory epithelium | | UBERON:0001997 |
| embryo stages S18–S32 | tissue `developmental_stages` | UBERON:0000068 embryo stage (lab stage kept in submitter_comment; see the known audit under "After every posted") |
| hatchling | | UBERON:0000092 post-embryonic stage |
| (not in the sheet) | tissue `collection_geographical_location` | USA, as on -36 and -52 (not in the lab's sheet; confirm with the lab if unsure) |
| dissociation_method | tissue `submitter_comment` | `dissociation_method: mechanical` |

### Asking the lab for missing facts

When only the lab can supply a fact (a pool count, a stage), offer to draft an email
for the user. Find the addresses in the user's recent mail threads with that lab. Make
it a Gmail **draft** only; the user sends it.

- Keep the email to the question. List the exact samples by `sample_name`, with
  species and stage so the lab can find them, and ask for the exact value.
- Leave out our modelling choices, other orders, progress news and what we will do
  with the answer.
- The Gmail tools can create drafts but not edit or delete them. A revision is a new
  draft, so tell the user to discard the old one.
- Once it is sent, the affected objects stay untouched until the lab answers. Record
  the hold in the order's memory note, so a later session doesn't start the change.

## Before preparing anything

1. **Collect the inputs:** the order id, the lab (`/labs/<lab>/`), the S3 prefix
   (`s3://czi-novogene/<lab-folder>/<order>/`), the user's submitter sheet (a copy of
   the current template), and the lab's sample metadata sheet. Sample metadata
   (donors, tissue types, stages) is not on S3; without the lab's sheet you can
   only do the file objects.
   - Both sheets are usually in the user's Drive, titled with the order id; search
     for it before asking, and tell the user which files you are using: link,
     title and tab for each, plus any same-titled files you set aside and why.
     The Drive reader shows only the first ~40 rows of a tab, so export the lab sheet as CSV and count rows against the S3 GroupIDs.
     Read every tab: an "ORIGINAL" tab may hold the lab's own wording.
   - The user's submitter sheet is often a copy of a previous order's sheet. If
     its tabs still hold old rows, ask the user to clear row 2 down on every tab
     first. Read the headers from it yourself; tabs may be renamed, and some start
     with an extra `#skip` column, which moves the paste cell from D2 to E2.
2. **AWS:** profile `biohub` is an assumed role sourced from SSO profile `lattice`.
   If calls fail with an expired token, ask the user to run
   `aws sso login --profile lattice`.
3. **Check what production already has.** Orders are often half done. Count each
   type for the lab and look at which belong to this order:
   `GET /search/?type=<Type>&lab.@id=/labs/<lab>/&limit=all&frame=object`
   for NonHumanDonor (or HumanDonor), Tissue, DropletBasedLibrary, SequenceFile,
   SequenceFileSet, RawMatrixFile, MatrixFileSet. Use `lab.@id`; `lab.name` gives a
   404, and so does a search with zero hits (a 404 here means "none", not "broken").
   Start from the first missing step, and reuse the existing aliases exactly.
4. **Survey the order on S3** (one recursive listing, saved to the scratchpad) and
   report before building rows. List only the order's prefix: a recursive listing
   of the whole `czi-novogene` bucket takes minutes. If you don't know the lab
   folder, `aws s3 ls s3://czi-novogene/ --profile biohub` lists them (Gillis is
   `gillis-czi-bcp/`, Marlow `marlow-metazoa-atlas/`).
   - GroupIDs (first folder below the order) and how many. A top-level
     `STARSolo/` folder in the order holds only order-wide pipeline reports
     (multiqc, trace) and is not a GroupID.
   - per GroupID: `raw/` (FASTQs or a uCRAM), `trimmed/` R1+R2, a
     `processed/starsolo/<Run>/h5/filtered_feature_bc_matrix.h5`
   - incomplete GroupIDs (for example only a uCRAM), and whether there are several runs
   - species per GroupID, from the run's `resolved_run.txt` (`species`,
     `genome_dir`, `assay`, `library_id` = raw or trimmed, `r1_files`, `r2_files`)
5. **Check the genome value exists** for every species:
   `GET /profiles/raw_matrix_file.json` and read the `genome_assembly` enum. The
   value is the bare accession (little skate = `GCF_028641065.1`) or a
   `lab_assembled_<name>_v01` build. The mapping from STARsolo `genome_dir` to
   assembly is the sheet `bcp_reference_sources` (ask the user for the link). If a species has no value
   (beroe and sclerodactyla had none on 2026-12-12), the matrices for it are
   blocked on a DB2 schema change (always a Story); say so early. Everything up to
   the sequence file sets can still go ahead.

## Order of objects

Each row links to the one above it, so this order is fixed.

| # | Tab (profile) | One row per | Alias used so far | Comes from |
|---|---|---|---|---|
| 0 | controlled_term | missing ontology term | the term id | only if a taxon / tissue / stage / technology term is absent |
| 1 | non_human_donor | animal | `<lab>:donor-<id>`; pooled animals `<lab>:donor-<pool id>_<n>` | lab sheet |
| 2 | tissue | sample | `<lab>:<sample_name>` | lab sheet |
| 3 | droplet_based_library | GroupID | `<lab>:<GroupID>_GEX` | lab sheet + S3 |
| 4 | sequence_file | FASTQ | `<lab>:<file name>` | S3 |
| 5 | sequence_file_set | R1/R2 pair | `<lab>:<file name up to _L001>` | S3 |
| 6 | raw_matrix_file | STARsolo h5 | `<lab>:<GroupID>_GEX_starsolo_filtered_feature_bc_matrix.h5` | S3 |
| 7 | matrix_file_set | order | `<lab>:<order>_mfs` | the rows from step 6 |

If the lab already has objects, copy their alias pattern rather than this table
(Marlow uses `<lab>:<GroupID>_<lab donor_id>` for tissues, `<lab>:<GroupID>` for
libraries and `<lab>:<GroupID>_starsolo_filtered_feature_bc_matrix.h5` for matrices,
none with `_GEX`). `CRO_group_identifier` on the
library is the GroupID with no modality suffix; the alias carries `_GEX`.

To see what a finished object looks like, fetch one from a completed order
(`/labs/andrew-gillis/`, order NVUS2024101701-36) with `frame=object` and mirror
its fields. That is more reliable than remembering.

## How to hand over rows

1. Ask the user to create the tab ("Set profile name") and paste its **header row**
   to you. Headers start `#response  #response_time  uuid`, then `aliases`, then the
   required fields, then the rest.
2. Build the rows **by header name**, in exactly that column order, starting at
   `aliases`. Never rely on the extractor's own column order: it differs from the
   tab (sequence_file's `file_size` / `read_count` placement, an extra `dbxrefs`
   on sequence_file_set).
3. Give a tab-separated block to paste at **D2**, with no header line. Write it to
   a file in the session folder too when it is more than a few rows.
4. Cell formats:
   - arrays are JSON lists: `["lab:alias1", "lab:alias2"]`, `[{"feature_type": "gene", "feature_count": 21024}]`
   - links are aliases (`lab:name`) or `/labs/<lab>/` style paths
   - booleans are `TRUE` / `FALSE`
   - a value starting with `+` or `=` (base64 checksums do this) is read as a
     formula by Sheets: prefix it with an apostrophe and tell the user
   - leave optional columns empty rather than inventing values
   - controlled_term aliases must match `^lattice:[a-z0-9]+(_[a-z0-9]+)+`: lowercase,
     digits and underscores only, so `post-hyoid` becomes `post_hyoid`
     (`lattice:uberon_post_hyoid_pharyngeal_arch`). A hyphen fails Validate.
5. The user runs Validate, then POST, and tells you.

For a later correction use **PATCH selected columns**: the user selects only the
columns to send. Give them `uuid` plus those columns. `verify_posted.py` checks a
PATCH too: pass `--columns uuid,<col>,...` and it looks objects up by uuid. PATCH replaces a list
wholesale, so a list column must carry the complete list, not the addition.

## The file steps (4 to 7)

Extraction uses lattice-tools `bcp/file_extract` from **`main`** (STARsolo h5 and
trimmed-FASTQ support is merged there; don't use an older feature-branch copy).
The local checkout `~/github/Lattice-Data/lattice-tools` is often on another
branch, so don't switch it: `git fetch origin main`, then
`git archive origin/main bcp | tar -x -C <scratchpad>/lt_main` and run from
`<scratchpad>/lt_main/bcp/`. On -52 this gave the same FASTQ rows as the worktree.

**Rows come from `scripts/build_rows.py`**, not hand-written code. Run
`file_extract` first, save the tab's whole header row (as the user pasted it, from
column A: `#response`, `#response_time`, `uuid`, `aliases`, ...; the script stops
without `uuid` before `aliases`, since it can't place the paste cell) to a file,
then (paths are relative to the repo root):

```
python3 -I .claude/skills/lattice-order-submission/scripts/build_rows.py library|fastq|sets|matrix|mfs \
  --order-uri s3://czi-novogene/<lab-folder>/<order>/ --lab <lab> \
  --header header.txt -o out.tsv [--fastq-tsv X] [--h5-tsv X] [options]
```

- It fills columns by header name from `aliases` on (anything before `aliases`,
  such as `#skip` / `#response` / `uuid`, is left out; every column after it is
  kept, empty if the script doesn't fill it, so the block lines up with the tab).
  It prints the paste cell (D2 or E2) and a `columns (for verify_posted.py
  --columns)` line to pass to the check after the POST. It stops if the header
  lacks a column it fills.
- It reads `resolved_run.txt`, the stored checksums (head-object) and
  `star/Log.out` itself. The checks covered by the sections below all run in the
  script:
  - every file is under the order prefix; no alias appears twice
  - one STARsolo run folder per GroupID, and that folder has `resolved_run.txt`
  - `fastq` and `sets`: each FASTQ is an R1 / R2 STARsolo read (from `r1_files` /
    `r2_files`, parsed as `file_extract` does: comma- or space-separated, paths
    cut to the file name), from the folder it read (`library_id`: `raw/` or
    `trimmed/`; with no usable `library_id` it warns, and stops if the name is
    in two folders); each set is a pair STARsolo read together; one R1 and one
    R2 per set; R1 = R2 read counts
  - `matrix`: the h5 is `<GroupID>/processed/starsolo/<that run>/h5/filtered_feature_bc_matrix.h5`,
    and `derived_from` matches `resolved_run.txt`
  - sizes match S3, FULL_OBJECT checksums, the apostrophe on `+`/`=` checksums,
    and a 150k+ cell warning

  Any failure stops it without writing. A FASTQ or set whose GroupID has no
  STARsolo run stops it too; `--allow-missing-run` builds it anyway (ask first).
  `library` builds rows only for GroupIDs with a STARsolo run and warns about the rest.
  No value may hold a tab or line break (it would break the row).
- A run that pooled several FASTQ pairs (top-up sequencing, sometimes from a
  sibling order) is accepted with a WARN: `derived_from` lists every file, and
  files from another order must already be on production before the matrix is
  posted. Tell the user; the library comment names only the first file's run and barcode.
- The vendor named in the library comment and the mfs description comes from the
  bucket name (`czi-novogene` gives Novogene); pass `--vendor` for any other bucket.
- Aliases default to the Gillis -36 pattern. For another lab pass templates:
  `--tissue-alias`, `--library-alias`, `--matrix-alias`, `--mfs-alias`
  (placeholders `{lab}`, `{sample}` = GroupID, `{order}`). Marlow libraries and
  matrices fit (`--library-alias '{lab}:{sample}'`, `--matrix-alias
  '{lab}:{sample}_starsolo_filtered_feature_bc_matrix.h5'`), but its tissue alias
  `<lab>:<GroupID>_<lab donor_id>` needs the donor id, which no template has.
  There, fix the `samples` links by hand from the lab's existing tissues, and say so.
- `matrix` requires `--genome-assembly` and `--reference` (the text after
  "Reference: "); `mfs` takes `--mfs-description` (default "… (<n> samples)").
  Other defaults: `--platform "Ultima Genomics UG 100"`, `--pilot false`,
  `--technology EFO:0022604` with `--technology-label "10x 3' v4"` (the label
  goes into the library description; change both together).
- Tested 2026-12-18 by regenerating all five -52 file tabs: identical to what was
  posted. Donor and tissue rows are not covered: they depend on the lab's sheet.

The sections below explain what the rows contain and why.

**FASTQs and sets**

```
python3 -m file_extract fastq <s3 order uri> --lab <lab> --cro-order <order> \
  --is-pilot-order false --sequencing-platform "<platform>" --no-require-raw -q -o <out.tsv>
```

`--no-require-raw` is what lets it pick up `trimmed/`. Its sequence_file_set sheet leaves `library` empty in this
mode: fill it from the GroupID in each file name, and check run and barcode match.
Every FASTQ carries an ERROR "missing file set" until its set is posted; that is expected. Keep only the folder
STARsolo read. Do not use the `trimmed_fastq` mode: it models trimmed FASTQs as
derived from the CRAM with no set, which contradicts the FASTQ-only decision. For
a set from trimmed files, add a `submitter_comment` saying they are Biohub-trimmed
from the uCRAM delivery and the uCRAMs are not registered.

**Matrices**

```
python3 -m file_extract h5 <s3 order uri> --lab <lab> --pipeline starsolo -q -o <out.tsv>
```

- Needs h5py, fsspec and s3fs. It reads each h5 fully for the md5 (about 270 MB
  per matrix on average so far), so estimate first on big orders.
- Its end summary ("checksum OK: 0 | introspect OK: 0") is misleading; read the
  per-row `*_error` columns instead.
- Row values: `file_format` h5, `software` STARsolo, `is_multiplexed` FALSE,
  `samples` = the tissue alias, `derived_from` = the two FASTQ aliases named in
  `r1_files` / `r2_files`, `observation_count`, `feature_counts`, `file_size`,
  `md5sum`, `crc64nvme_base64`, `genome_assembly` from step 5 above.
- `description`: "STARsolo filtered gene expression matrix from the Biohub pipeline
  (run <Run>, assay <assay>). Reference: <--reference text>". Pass the species and
  assembly in `--reference`, e.g. `--reference "Leucoraja erinacea, GCF_028641065.1."`.
- `software_version`: line 1 of `<Run>/star/Log.out` beside the matrix reads
  `STAR version=2.7.11a`. Fetch the first 4 KB of each (`--range bytes=0-4095`) and
  use the bare version. If the log is missing, leave the cell blank and report it;
  never fill in a default. (`build_rows.py` does this for you.)
- Check each matrix's species against the donor's taxon on production before
  handing rows over.

**Checksums.** The biohub role is denied `GetObjectAttributes`, so the extractor's
CRC column comes back as an error. Get the stored value instead with
`aws s3api head-object --bucket <b> --key <k> --checksum-mode ENABLED --profile biohub`
(`ChecksumCRC64NVME`; confirm `ChecksumType` is FULL_OBJECT and `ContentLength`
matches the row).

**Matrix file set.** One row: alias `<lab>:<order>_mfs`, lab, a description
(default "STARsolo filtered gene expression matrices for <vendor> order <order>
(<n> samples)."; use `--mfs-description` to add the species), and `raw_matrix_files` = every matrix alias from step 6.
Plan it together with the matrices: until it is posted every matrix carries an
ERROR audit "missing file set". With several hundred matrices in one set, the POST
may return a gateway 502 even though it committed; check by alias before retrying.

## After every "posted"

1. Wait if needed: the search index lags a few minutes behind a POST. Fetching by
   alias (`GET /<lab>:<alias>/?frame=object`, URL-encoded) works at once.
2. Count: the number on production equals the rows handed over (`verify_posted.py`
   prints both, and flags a key that appears on two rows).
3. Compare every submitted field against the row you built, and report the number
   of mismatches (it should be 0), not just "looks good". Use
   `.claude/skills/lattice-order-submission/scripts/verify_posted.py`: give it the
   paste file and the `columns` line `build_rows.py` printed (for rows you built by
   hand, the tab's column names from `aliases` on), and it resolves the links,
   compares the fields, counts the audits and saves an alias-to-uuid map. Run it with `python3 -I`. Give it the
   paste file exactly as handed over: it strips the apostrophe from `'+...` cells
   itself. It ends with `audits: none on N objects`, `AUDIT` lines, or
   `audits: check FAILED`; anything else means the audit check didn't run. It
   stops on an empty paste file, and exits 1 on a missing row, a mismatch, a
   duplicate row or a failed audit check;
   audits themselves don't change the exit code (some ERRORs are expected, see
   below), so read them.
4. Read the audits (`frame=audit` or the `audit` key on the default frame). ERROR
   audits must be explained or fixed before moving on. Known ones:
   - "missing file set": the FASTQs until their sets are posted, and the matrices
     until the mfs is posted
   - WARNING "missing software version": the version hasn't been patched yet
   - ERROR "invalid developmental stage" on tissues with UBERON life-cycle stage
     terms (e.g. UBERON:0000068 embryo stage): a fix is merged, and the audit
     clears once production is released with it. Check the `app_version` on production's home page before
     calling it a real problem.
5. Report in a few lines: what is there, the uuids, what is still open, the next tab.

When the order is finished, give the totals per type and confirm there are no
audits left.

## Stop and ask

- an alias, `sample_name` or GroupID that looks like a typo (`3prim3`)
- a GroupID with missing pieces, or more than one STARsolo run for a library
- a species with no `genome_assembly` value, or one you can only guess from a prefix
- a sample that is on S3 but not in the lab's sheet, or the reverse
- STARsolo read different files than the ones already registered
- a pooled sample without an exact animal count
- anything that would change or delete an existing production object, including
  fixes to earlier orders found along the way

Worth mentioning without stopping: unusually high cell counts (150k+ in one
library), which the user may want to raise with Biohub.

## Finishing

Update the user's memory note for the order (what was posted, uuids of the set
objects, decisions made), and tell the user anything in this runbook that turned
out wrong or missing so it can be corrected.
