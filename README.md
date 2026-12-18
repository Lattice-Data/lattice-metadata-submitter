# Lattice metadata submitter

Spreadsheet-based metadata submitter (Google Sheets + Apps Script) for the **Lattice** metadata portal.

## Installation

Make a copy of the following spreadsheet: <https://docs.google.com/spreadsheets/d/1MiRfW0LJzCldl_NFGURbQuH6UJ-ydbQm1Gn1h_edGew/edit?usp=sharing>

Click on the menu item `Lattice v…` and then `Authorize for LATTICE`. You will see an error message `Authorization Required`. Click on `Continue`, choose your Google account. Click on `Advanced` and `Go to … Metadata Submitter (unsafe)` and then click on `Allow`.

To build and deploy a new spreadsheet directly from a code, see [INSTALL.md](docs/INSTALL.md).

### Authorization

Get a key/secret pair from the portal's `Profile` menu. Click on menu `Authorize for LATTICE` and enter your access key and secret.

### Endpoint

The **Set endpoint** dialog lists these four supported API bases (always valid): `https://lattice-api-dev.demo.lattice-data.org`, `https://api.sandbox.lattice-data.org`, `https://api.staging.lattice-data.org`, and `https://api.data.lattice-data.org`. They are spelled out in code and do not depend on the wildcard rule.

Separately, **additional** API origins may be allowed if they are `https://` hosts ending in **`.demo.lattice-data.org`** (no path, no query); see `ADDITIONAL_LATTICE_API_ENDPOINT_REGEX` in [`functions/Endpoint.js`](functions/Endpoint.js). If an API host differs from the browser UI host, add a mapping in `ENDPOINT_MAP_API_TO_UI` in that file so search and profile links open the correct UI.

### Profile

Create a new sheet and click on menu `Set profile name`. An endpoint is set for each sheet. Only `snake_case` (recommended) or capitalized `CamelCase` works. For example, `measurement_set`, `sequence_file`, `document`, and `Lab`. The script will automatically create a template row for the given profile.

Allowed profile names come from the portal (`GET {endpoint}/profiles?format=json&frame=object`), cached for several hours, with fallback to the static list in `functions/Endpoint.js`. After a portal release, use **Tools → Refresh profile list from portal** to refresh the cache.

## Functions

This metadata submitter converts each row into a JSON object and then submit it to the portal.

You can skip any row by setting its `#skip` cell to `1` (any value other than blank, `0`, `FALSE` or `no` skips it) or by hiding the row itself (right-click on the selected rows and `Hide`).

Also, if cell's value is empty for a certain property then such property is simply ignored (not included in the JSON object when being sent to the portal).

### GET

GET will send a GET request to the portal and will convert retrieved metadata to a row on the sheet.

Lists of links, such as `derived_from`, are written as bare uuids rather than `@id` paths. The portal stores uuids and accepts them on POST, PATCH and PUT, and they take much less room in a cell.

### POST

POST sends a POST request to the portal. Use this to submit a new metadata and generate an accession/ID.

### PATCH

PATCH will send a patch request to the portal in order to patch properties of **SELECTED** columns. Only selected columns will be affected by this request. Properties in other columns will not be included in the request.

A list property is **replaced** by the list in the cell. To add items to a list instead, see below.

### PATCH (append to lists)

Select one or more list columns and click on `PATCH selected columns (append to lists)`. In each cell, put only the items to add as a JSON list, e.g. `["lab:new-alias"]`.

For each row, the script reads the object's current list from the portal, adds the items that are not there yet, and sends the merged list. Nothing is removed and nothing is added twice, so running it again is safe. Rows for the same object are combined into one update. If someone else changes the object at the same moment, the portal refuses the write and the script re-reads and retries.

When a row succeeds, its cell is replaced with the full list from the portal. Linked items (e.g. `documents`) can be given as uuids, aliases or `@id` paths; they are written back as uuids, as GET writes them. Each row needs a value to find the object by, such as `uuid`. A list you are appending to can't be used for that, so appending to `aliases` needs a `uuid` column.

If rows are sorted, moved or edited while it runs, those rows are left alone and the final message says so. Run it again to finish them.

### Long lists (more than one column)

A Google Sheets cell holds at most 50,000 characters, which as a JSON list is about 1,300 uuids or 900 `@id` paths (one reason lists of links are written as uuids). A list property such as `derived_from` can therefore continue in further columns named `derived_from#2`, `derived_from#3`, and so on. Each holds an ordinary JSON list, and the parts are joined in order. This works for any list property.

- Validate, POST, PATCH, PUT and Export read the parts as one list. The first column may be empty while a later part has items. A part that is not a JSON list is reported in `#response` for that row, and the row is not sent.
- GET, and the write-back after POST or `PATCH selected columns (append to lists)`, spread a long list over as many columns as needed. Missing header columns are added at the right end of the header, and parts a shorter list no longer needs are blanked.
- In `PATCH selected columns` and `PATCH selected columns (append to lists)`, selecting any part selects the whole list, so the portal never receives a truncated list.
- The object is still found by the first alias in the `aliases` column when `aliases` spans columns.
- `#response` shows the portal's answer with each long list cut to its first three items and a count, e.g. `"… 2,497 more, 2,500 in all"`, so it fits in its cell. A POST is answered with the whole new object, long lists included.
- `Highlight sheet with profile schema` styles `derived_from#2` like `derived_from`. A `#2` column for a property that is not a list is flagged as unknown.

To try it against the dev portal, see [`docs/MANUAL_TEST_LONG_LISTS.md`](docs/MANUAL_TEST_LONG_LISTS.md); `scripts/long_list_cells.py` makes the cells.

### PUT (Admin only)

PUT sends a PUT request to the portal so that the whole metadata on the portal is replaced with a row on the sheet. **Beware that this will remove any missing properties on the sheet from the portal**.

Before you PUT to the portal, make sure to GET the metadata with GET (ADMIN) first.

### Attachment

For a profile with `attachment` property (e.g. `document` profile), you can define `attachment` column as a JSON string `{"path":"/GOOGLE/DRIVE/PATH/TO/FILE/me.pdf"}`.

It is recommended to make a local directory for document files only on your computer, and then drag and drop the folder itself to your Google Drive. Then all files in it will be transferred to Google Drive while keeping the directory structure.

### Local file uploading (sidebar)

You can directly upload local files to portal's S3 bucket on the upload sidebar. Use it after POSTing metadata to the portal. Make sure that there is at least one identifying property in the header (e.g. `accession`, `uuid`).

Click on menu `Lattice` - `Upload local files (sidebar)` and it will automatically add two columns to the current sheet: `#upload_status` and `#upload_abspath`. Define absolute paths of files to be uploaded under the column `#upload_abspath`. `#upload_status` will show uploading status.

On the sidebar, you need to drag and drop a root folder that contains all files to be uploaded. Such action is necessary to grant read permission of files to the sidebar. Therefore, make sure that all files are organized under a single root directory.


### Local file uploading (S3 command line)

Install AWS CLI first on your local computer/cluster where your files are.

```bash
pip install awscli
```

Click on menu `Lattice` - `Generate S3 command line for file uploading` and then the script will generate required columns for the feature: `#upload_abspath` and `#upload_cmd`. Define `#upload_abspath` for each row and click on the menu again. Use shell command line under `#upload_cmd` column to manually upload your files to the portal.

## Property legends

Color and style represents a type of property.

### Property color

- <span style="color:blue">Blue</span>: Identifying property
- <span style="color:red">Red</span>: Required property
- <span style="color:gray">Gray</span>: Admin-only/non-submittable property
- <span style="color:black">Black</span>: Submittable property

### Property style

- <span style="text-decoration:underline">Underline</span>: Searchable property
- ***Italic+Bold***: Array type property

## Developer notes

See [`DEV.md`](docs/DEV.md) for details how to maintain this tool.

## Claude Code skill

[`.claude/skills/lattice-order-submission/`](.claude/skills/lattice-order-submission/SKILL.md) is a Claude Code skill for submitting a BCP sequencing order through this sheet: it prepares paste-ready rows tab by tab from S3 and the lab's metadata, and checks production after each POST. Its scripts are read-only (S3 via the `aws` CLI, production via GET with `LATTICE_ACCESS_KEY_ID` / `LATTICE_SECRET_ACCESS_KEY`); the person using the sheet still does every Validate and POST.
