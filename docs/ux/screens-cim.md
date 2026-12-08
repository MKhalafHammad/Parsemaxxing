# CIM, spec bundle and format screens (Phase 17c)

Status: **built in Phase 17c; updated after the [17c review](reviews/17c.md)** (accepted deviations and API changes are folded in below; open fixes are listed in the review). Source: design 7.16, 7.17, 7.12 "Spec bundles", D10; the Phase 17c contract (API in `api/cim_api.py`, settings `cim.min_fit` and `cim.library_required`). Where this file and the CIM parts of [screens-environments.md](screens-environments.md) or [screens.md](screens.md) differ, this file wins for Phase 17c. Words follow [copy.md](copy.md); accessibility rules in [accessibility.md](accessibility.md) apply and are not repeated.

What Phase 17c builds in the UI:

| Screen | Route | Replaces |
| --- | --- | --- |
| CIM library (list, upload) | `/environments/cim-library` | The disabled "CIM library Planned (Phase 17c)" tab in `components/environments/section.tsx` |
| CIM version page | `/environments/cim-library/[version]` | new |
| Data model view | `/environments/cim-library/[version]/models/[model]?dataset=` | new |
| Spec bundles (list, upload, collect) | `/environments/spec-bundles` | new (decision below) |
| CIM and versions tab | `/environments/[env]/cim` | The `planned: "17c"` tab in `env-context.tsx` |
| Overview tab "Versions" panel, Sandbox tab install line | existing tabs | The two "Planned (Phase 17c)" lines in `components/environments/tabs.tsx` |
| Profile review: format check | run workspace, phase `profile` | The "Format" and "CIM targets" rows in `components/run/profile-review.tsx` |
| Approval report: Data model selection | run workspace, approval | Adds to `Decisions` in `components/run/approval.tsx` |
| New run sheet: file types | `components/board/new-run-sheet.tsx` | `accept=".log,.txt,.json,.csv,.gz"` |

**Decision (ux): spec bundles live under Environments, as a fourth section tab "Spec bundles"** next to "CIM library". Both are per-version libraries that every environment of that version uses, both are uploaded by the same admin for the same reason (an environment's version), and Knowledge (Phase 20) is not built. Knowledge will list spec bundles as its tier 1 source and link here; it does not get its own upload. The environment's CIM and versions tab shows the bundle for each of its Splunk versions and links here.

Not in 17c, shown nowhere (no disabled placeholder needed): a setting lookup inside a spec bundle, downloading a CIM package back out of the library (see owner decision O3), the deployment plan's CIM re-check (Phase 18), correcting a data model choice from the report (planned report-correction feature).

## Fixture used by this spec and by `web/e2e/cim.spec.ts`

| Object | State |
| --- | --- |
| CIM library | `6.3.0` (uploaded by Avery 2026-12-01, 22 models) and `8.5.1` (uploaded by Avery 2026-12-02, 26 models, one model's description is `<img src=x onerror=alert(1)>`) |
| `lab` | Sandbox, Splunk 10.6.1, CIM 8.5.1 read over REST; spec bundle 10.6.1 collected from lab |
| `globex-prod` | Production, Globex, connected, Splunk 10.6.1, CIM 8.5.1. Local changes: `Authentication` modified (a field `src_user_role` added, `action` expected values add `locked`), `Change` unknown (shape not readable), the rest same. `use_modified` false. Sandbox `lab`. |
| `initech-prod` | Production, Initech, connected, Splunk 10.4.2, CIM 8.6.0: **no matching upload** (blocked), **no spec bundle for 10.4.2** (key check skipped). Sandbox `lab`. |
| `globex-offline` | Production, Globex, handoff only, Splunk 10.4.2 and CIM 6.3.0 entered by Avery. Sandbox `lab` (CIM differs: install offered). |
| Run `3f9a21c0` | Awaiting approval. Catalog: library 8.5.1, package definitions. Categories: `traffic` → Network_Traffic / All_Traffic, fit 0.86; `ips` → Intrusion_Detection / IDS_Attacks, fit 0.41 with `reason_cites_unseen` true; `heartbeat` → no fit. Unmapped value `reset` (12 events) on `action`. Rejected: Web (0.22), Network_Sessions (0.35). Selection re-run once. The mapper's `traffic` reason contains `<script>alert(2)</script>`. Key check skipped is false (bundle 10.6.1). |
| Run `5b7e0d14` | Needs profile review. Code detected `cef` (confidence 0.92); Profiler said `kv`. |
| Run `8d02aa71` | Needs profile review. Code and Profiler agree: `syslog_payload` with payload `cef`, encoding `utf-16le` (BOM), time source `payload`. |
| Run `a41c9e55` | Version registered. CIM ran on the bundled test catalog (`cim.library_required` false); no spec bundle for its Splunk version (key check skipped). |
| Run `0c7731be` | Version registered before Phase 17c: no `cim_selection`. |

Users: `Avery` (admin), `Riley` (viewer).

## Rules for every screen here

| Rule | How |
| --- | --- |
| Name the version and the environment | "Splunk_SA_CIM 8.5.1", "spec bundle for Splunk 10.4.2", "CIM and versions for initech-prod". Never "this package" alone. |
| Libraries are shared, environments are isolated | The CIM library and spec bundles pages list which environments run each version (names only, they are shared resources). An environment tab shows only its own values; its local changes are never shown on another environment's page or on the library page (the library page says "Modified in 1 environment" with the count only; names are on each environment's tab). |
| Write-once | No delete, replace or edit for an uploaded CIM package or spec bundle. The pages say "Kept for good; not shipped or shared outside this install." |
| Uploaded content is data | Model names, dataset names, field descriptions, expected values, spec descriptions, member names in refusals, agent reasons and sample lines are React text nodes. No `dangerouslySetInnerHTML`, no Markdown, no links built from them. |
| Never "passed" when not checked | A skipped key check, an unknown local-changes result and a fallback to the bundled catalog each have their own word and warning tone. None of them renders as a green check. |
| Admin actions for viewers | Upload, collect, refresh, enter installed version, choose definitions and install on the sandbox are visible to viewers with `aria-disabled="true"` and "Admin only" (`<AdminOnly>`). Viewers read everything. |
| Not filtered by customer | CIM library and Spec bundles show "Not filtered by customer" next to the title; the context switcher hides nothing. Highlighting the rows of environments in context is a follow-up (17c review F9), not required for 17c. |

## Status words on these screens

Icon plus word plus tone; never colour alone ([copy.md](copy.md#cim-and-spec-bundles)).

| Where | State | Word | Tone |
| --- | --- | --- | --- |
| Library row | uploaded | Uploaded | good |
| Library row | installed somewhere, no upload | Missing | bad |
| Environment CIM | library has the installed version | Matches the library | good |
| Environment CIM | no upload for the installed version | CIM work blocked | bad |
| Environment CIM | no `Splunk_SA_CIM` installed | Not installed | warning |
| Environment CIM | version not known (handoff, not entered; or read failed) | Unknown | neutral |
| Local changes, per model | hashes equal | Same as package | good |
| Local changes, per model | hashes differ | Modified in this environment | warning |
| Local changes, per model | in the environment only | Only in this environment | neutral |
| Local changes, per model | in the package only | Not found in this environment | warning |
| Local changes, per model | REST shape not readable (pending Q21) | Unknown | neutral, with "never treated as the same" |
| Spec bundle row | collected from the sandbox | Collected from lab | good |
| Spec bundle row | uploaded | Uploaded | good |
| Spec bundle row | an environment runs this version, no bundle | Missing: key check skipped | warning |
| Gate, run, report | no bundle for the target version | Key check skipped | warning |
| Catalog source (run, report) | library, package definitions | Splunk_SA_CIM 8.5.1 (package) | neutral |
| Catalog source | library, environment's modified definitions | Splunk_SA_CIM 8.5.1, modified in globex-prod | warning |
| Catalog source | bundled fallback | Bundled test catalog | warning |
| Format check | code and Profiler agree | Agree | good |
| Format check | they disagree | Disagree: pick one | waiting |
| Data model selection | category with no model | No CIM model fits | neutral |

---

## Environments section tabs

`/environments` section tabs become: **Environments · Customers · CIM library · Spec bundles** (links, `aria-current="page"`, as built in Phase 17). The disabled "CIM library Planned (Phase 17c)" item goes.

## CIM library `/environments/cim-library`

- **Purpose:** the `Splunk_SA_CIM` packages, one per version, whose data model definitions every CIM check uses; and which installed versions are still missing.
- **Primary action:** Upload Splunk_SA_CIM… (admin).
- **Header:** `h1` "Environments" with the section tabs (as today); under the tabs an `h2` "CIM library", line "Data model definitions for CIM checks, one package per CIM version. Kept for good; not shipped or shared outside this install." and "Not filtered by customer".
- **Content, in priority order:**
  1. Missing banner (only when a Missing row exists), `role="status"`: "**CIM work is blocked for 1 environment.** initech-prod runs Splunk_SA_CIM 8.6.0, which isn't in the library. [Upload Splunk_SA_CIM 8.6.0…]". With more than one, "for 3 environments" and the first two names, "+1 more".
  2. Table, caption "CIM library" (visually hidden), Missing rows first, then versions newest first:

| Column | Content |
| --- | --- |
| Version | `8.5.1` as a link to the version page (Missing rows: text, no link) |
| Status | Uploaded / Missing (icon plus word) |
| Data models | "26 models" (Missing: "Not uploaded") |
| SHA-256 | 12-character prefix, monospace, full value in the accessible name and a tooltip, with "Copy SHA-256 of Splunk_SA_CIM 8.5.1" |
| Uploaded | "Avery · 2026-12-02" (relative time on hover per [copy.md](copy.md#voice)) |
| Installed in | Environment names as links to their CIM and versions tab, sandboxes marked "(sandbox)"; "Nowhere yet" |
| Action | Missing rows: [Upload Splunk_SA_CIM 8.6.0…] (admin), and "Splunkbase page" external link (opens in a new tab, says so in its accessible name) |

- **Upload dialog** (title "Upload Splunk_SA_CIM"):
  - Opened from the primary action, a Missing row or the banner. From a Missing row the dialog says "Expected version: 8.6.0 (installed in initech-prod)" and the result is checked against it.
  - Note, always visible above the file field, not in a tooltip:
    "Download Splunk_SA_CIM from Splunkbase under your own account and its terms. Parsemaxxing never ships, fetches or shares this package. It is stored only in this install, kept for good, and nothing in it is run when you upload it: only `default/app.conf` and the data model files are read. Installing it on a sandbox later runs it there."
  - Rule line: "Accepted: Splunk_SA_CIM 6.3.0 or later and below 9.0.0, as a `.tgz` or `.spl` file up to 64 MB."
  - File input, `accept=".tgz,.spl,.tar.gz"`.
  - **Splunkbase checksum (optional)** (built after the API change, accepted): a text field, monospace, help "The SHA-256 Splunkbase shows for this download. The upload is refused if the file doesn't match it."; a value that isn't 64 hex characters shows "Use the 64-character SHA-256 from the Splunkbase page." (`aria-invalid`) and keeps Upload disabled. Sent as `expected_sha256`; a mismatch is the `checksum_mismatch` refusal below.
  - Buttons: Cancel, Upload (primary, disabled until a file is chosen).
  - Progress in a `role="status"` region: "Uploading Splunk_SA_CIM… 40%" then "Reading the files…". **The dialog stays open until the result** (17c review F1): while sending, Cancel, Escape and the close button are disabled, so a refusal is never lost. There is no toast. (Changed from "can be closed while it reads"; reading a 64 MB package takes seconds.)
  - Success (dialog content replaced, focus to its heading): "**Splunk_SA_CIM 8.5.1 added.** 26 data models read. SHA-256 `…` (full, Copy)." When opened for an expected version: "initech-prod can run CIM work again." Buttons: [Open 8.5.1] [Done].
  - Version differs from the expected one: success, plus a warning line "This is 8.5.1; initech-prod runs 8.6.0, so it stays blocked."
  - Refusal: the [error pattern](copy.md#error-pattern) inside the dialog, `role="alert"`, focus moves to it, the file field stays for another try. Messages in [Refusal messages](#refusal-messages).
- **States:**

| State | What the user sees |
| --- | --- |
| Loading | Table skeleton, 2 rows, "Loading the CIM library…" in `role="status"` |
| Empty, admin | "No CIM packages yet. CIM checks need the Splunk_SA_CIM version each environment runs, downloaded from Splunkbase by your team. [Upload Splunk_SA_CIM…]". If environments report versions, their Missing rows show instead of this text. |
| Empty, viewer | "No CIM packages yet. An admin uploads them." |
| Error | Error pattern: "Couldn't load the CIM library." / "The engine could not be reached." / "Try again in a moment." [Try again] |
| Viewer | Same table; upload buttons disabled "Admin only"; banner without its button |

## CIM version page `/environments/cim-library/[version]`

- **Purpose:** what one uploaded `Splunk_SA_CIM` version contains and where it is used.
- **Primary action:** none (viewing).
- **Header:** breadcrumb "Environments / CIM library / 8.5.1"; `h1` "Splunk_SA_CIM 8.5.1"; full SHA-256 with Copy; "Uploaded by Avery, 2026-12-02 · 26 data models · 3.1 MB"; "Installed in: lab (sandbox), globex-prod"; "Modified in 1 environment" when any environment's local changes differ for this version (count only, see the isolation rule).
- **Content:** filter box "Filter data models" (client-side, `?q=`); table, caption "Data models in Splunk_SA_CIM 8.5.1":

| Column | Content |
| --- | --- |
| Data model | Name, link to the model view |
| Root datasets | `All_Traffic` (several: comma list) |
| Datasets | Count including children |
| Fields | Count on the root dataset(s) |
| Required | Count of recommended fields on the root (the rule code uses) |
| Tags | Tags from the root constraint, monospace chips (`network`, `communicate`) |

- **States:** unknown version in the URL ("Splunk_SA_CIM 7.9.9 isn't in the library. [Open CIM library]"); loading; error pattern; filtered empty ("No data model matches "foo". [Clear filter]").
- **Viewer:** identical.

## Data model view `/environments/cim-library/[version]/models/[model]`

- **Purpose:** the exact definition code uses for one model: datasets, constraints, tags and fields with expected values. Answers "why does `action=locked` fail on Authentication?".
- **Header:** breadcrumb "Environments / CIM library / 8.5.1 / Authentication"; `h1` "Authentication"; "Splunk_SA_CIM 8.5.1 · definition hash `…` (full, Copy)".
- **Layout:** two columns at 1280 px and up, stacked below.
  - Left, `nav` "Datasets in Authentication": a nested list (`ul` inside `li`, no tree role) of datasets indented by parent, each a link setting `?dataset=`, the selected one with `aria-current="true"` and a bar plus bold label. Root first.
  - Right, the selected dataset (default: the first root):
    1. `h2` dataset name; "Child of All_Authentication" when it has a parent.
    2. Constraint as monospace text (`tag=authentication action=failure`).
    3. Tags: own and inherited chips; inherited ones say "from All_Authentication" in text.
    4. Fields table, caption "Fields of Failed_Authentication":

| Column | Content |
| --- | --- |
| Field | Monospace name |
| Type | `string`, `number`, `ipv4`… as in the package |
| Required | "Required" (word) when recommended on a root dataset; empty otherwise |
| Expected values | Monospace chips, first 8, then "+12 more" button (`aria-expanded`) |
| Description | Text, wraps |

    5. Inherited fields collapsed: "Inherited from All_Authentication: 14 fields [Show]".
- **States:** unknown model or dataset in the URL (message naming it, link back to the version page); loading; error.
- **Acceptance (with the CIM library and version page):** see [Acceptance](#acceptance-cim-library-version-page-model-view).

## Refusal messages

Shown in the upload dialogs (CIM package and spec bundle) with the error pattern. The first line is fixed per dialog; the second comes from the refusal reason; the third is the fix. Member names are shown as text, cut to 120 characters with "…".

| Reason (engine) | Why (second line) | What to do (third line) |
| --- | --- | --- |
| not a gzip tar | "The file isn't a .tgz or .spl archive." | "Upload the package file from Splunkbase unchanged." |
| link or device member | "It contains a link or device file: `<member>`." | "Splunkbase packages contain none. Download the package again." |
| absolute or `..` path | "A file path points outside the package: `<member>`." | Same as above |
| more than 2000 members | "It has more than 2,000 files." | "Check that this is Splunk_SA_CIM, not a bundle of apps." |
| member over 8 MiB | "`<member>` is larger than 8 MB." | Same as above |
| total over 64 MiB | "It unpacks to more than 64 MB." | Same as above |
| model JSON deeper than 64 | "The data model file `<member>` is nested more than 64 levels deep." | "Download the package again; a real data model file is never this deep." |
| more than 200 models | "It holds more than 200 data models." | Same as "Check that this is Splunk_SA_CIM" |
| no version in `app.conf` | "No version found in `default/app.conf`." | "Upload the Splunk_SA_CIM package itself, not another add-on." |
| version outside `CIM_ACCEPTED` | "Splunk_SA_CIM 5.3.0 is outside the accepted range: 6.3.0 or later and below 9.0.0." | "Splunk Enterprise 10.2 to 10.6 need 6.3.0 or later. Upload a version in the range." |
| same version, different bytes | "Splunk_SA_CIM 8.5.1 is already in the library with a different SHA-256 (`<first 12>`…)." | "Uploads are kept for good and never replaced. Check where this file came from." |
| same version, same bytes | Not an error: "Splunk_SA_CIM 8.5.1 is already in the library. Nothing changed." (status, good) | |
| `checksum_mismatch` (the optional Splunkbase checksum differs) | "Its SHA-256 doesn't match the Splunkbase checksum you entered." | "Download the package from Splunkbase again, or check the checksum you copied." |
| no data model files | "It holds no data model files." | "Upload the Splunk_SA_CIM package itself, not another add-on." |
| spec: no `.spec` files | "It holds no .spec files." | "Create the bundle with the command shown." |
| spec: no `splunk.version` | "No `splunk.version` file found." | "Create the bundle with the command shown, from `$SPLUNK_HOME/etc`." |
| spec: unsupported Splunk version | "Splunk Enterprise 9.4.2 is not supported." | "Parsemaxxing supports 10.2 and later (D10)." |
| spec: file over 4 MiB or over 50,000 settings | "`<member>` is too large to be a spec file." | "Create the bundle with the command shown." |
| spec: expected version differs (engine 409 `version_mismatch`, nothing saved) | Not a refusal: a warning box (icon plus words) in the dialog, "This bundle is for Splunk 10.6.1; initech-prod runs 10.4.2. Nothing is saved yet." with [Save it for 10.6.1] (resends with `confirm_mismatch`) and [Cancel] (closes the box, keeps the file). The version comes from the error's `version` field. After saving, the result adds "…so the key check stays skipped there." | |

Dialog first lines: "Splunk_SA_CIM wasn't added." / "The spec bundle wasn't added."

---

## Spec bundles `/environments/spec-bundles`

- **Purpose:** the Splunk settings each supported version knows, read from its `.spec` files, so the gate blocks a setting that doesn't exist in the target version and warns on a deprecated one.
- **Primary action:** Upload spec bundle… (admin). Secondary: Collect from lab (admin).
- **Header:** `h2` "Spec bundles", line "Settings each Splunk version knows, read from its .spec files. Without a bundle for a version, the settings key check is skipped for it, and runs and reports say so." "Not filtered by customer".
- **Content:**
  1. Missing banner, `role="status"`: "**The settings key check is skipped for 1 Splunk version.** initech-prod and globex-offline run Splunk 10.4.2, which has no spec bundle. [Upload spec bundle for 10.4.2…]".
  2. Table, caption "Spec bundles", Missing rows first, then versions newest first:

| Column | Content |
| --- | --- |
| Splunk version | `10.6.1` |
| Status | Collected from lab / Uploaded / Missing: key check skipped |
| Settings | "3,412 settings from 9 spec files"; expandable row (`aria-expanded`) lists each spec file with its count and deprecated count |
| SHA-256 | Prefix, full in accessible name, Copy |
| Added | "Avery · 2026-12-03" |
| Used by | Environment names on this version, links to their CIM and versions tab |
| Action | Missing rows: [Upload spec bundle for 10.4.2…] (admin) |

- **Collect from lab:** button "Collect from lab" (admin), busy "Collecting from lab…". Reads the sandbox's mounted `etc/system/README` and `etc/system/default/props.conf`. Result as a status line: "Spec bundle for Splunk 10.6.1 collected from lab: 3,412 settings." When it already exists: "lab's Splunk 10.6.1 already has a spec bundle. Nothing changed." When the mount is missing: error pattern "Couldn't collect from lab." / "The engine can't read lab's Splunk files: the read-only mount isn't set up." / "See docs/setup.md, Spec bundles, or upload a bundle instead." Hidden for viewers? No: disabled "Admin only".
- **Upload dialog** (title "Upload spec bundle"; from a Missing row "Upload spec bundle for Splunk 10.4.2"):
  1. "On any node that runs Splunk 10.4.2, run:" then the command in a read-only code block with [Copy command]:
     `tar czf specs.tgz -C $SPLUNK_HOME/etc system/README system/default/props.conf splunk.version`
  2. Note: "These files are part of your Splunk installation. Parsemaxxing reads only the .spec files, `system/default/props.conf` and `splunk.version`; it stores the result only in this install and never shares it."
  3. File input `accept=".tgz,.tar.gz"`, Upload.
  4. Progress and results as for the CIM upload; success "**Spec bundle for Splunk 10.4.2 added.** 3,380 settings read. The settings key check now runs for initech-prod and globex-offline."
- **States:** loading, error, empty admin ("No spec bundles yet. Collect one from lab, or upload one per production Splunk version. Until then the settings key check is skipped. [Collect from lab]"), empty viewer ("No spec bundles yet. An admin adds them; until then the settings key check is skipped.").
- **"Key check skipped" everywhere else:**

| Where | What it shows |
| --- | --- |
| Environments list card | Attention line "No spec bundle for Splunk 10.4.2: key check skipped" (warning) |
| CIM and versions tab | Per Splunk version row, see below |
| Run workspace, gate verdict of each attempt | A warning line in the verdict: "Key check skipped: no spec bundle for Splunk 10.6.1." Never counted as a passed gate rule. |
| New run sheet summary | "Settings key check: skipped (no spec bundle for Splunk 10.4.2)" with a link to Spec bundles |
| Approval report, "How it was validated" | A row "Settings key check" with "Skipped: no spec bundle for Splunk 10.6.1" (warning) or "Checked against Splunk 10.6.1: 0 unknown, 1 deprecated (`SHOULD_LINEMERGE`)" |

## CIM and versions tab `/environments/[env]/cim`

Header and tabs as on every environment tab (sticky identity). Content is this environment's only.

- **Purpose:** which CIM version this environment runs, whether CIM checks can use it, whether its data models differ from the package, and the spec bundle for its Splunk versions.
- **Primary action:** Refresh from <environment> (admin, connected environments). Handoff-only environments: Edit installed version (admin). Sandboxes: Install a CIM version on lab… (admin).
- **Content, in priority order:**

### 1. CIM (`h2` "CIM")

```
Splunk_SA_CIM 8.5.1                         [ok] Matches the library
Read from globex-prod over REST, 5 minutes ago        [Refresh from globex-prod]
Library: Splunk_SA_CIM 8.5.1, uploaded by Avery on 2026-12-02  [Open 8.5.1]
Runs for globex-prod use: package definitions
```

| Case | What it shows |
| --- | --- |
| Match | As above |
| Blocked | `role="status"` panel, bad tone, icon plus "CIM work blocked". First line exactly: **"Upload Splunk_SA_CIM 8.6.0, the version installed in initech-prod"**. Then "CIM checks for initech-prod can't run until then. Parsing stages still run, and runs end as parsing-only add-ons." [Upload Splunk_SA_CIM 8.6.0…] (opens the library upload dialog with the expected version) and the Splunkbase page link. |
| Blocked but `cim.library_required` is off (the engine sends `fallback`) | Same panel in warning tone. The sentence "CIM checks for initech-prod can't run until then. Parsing stages still run, and runs end as parsing-only add-ons." is **replaced** (not followed) by "Until then, runs use the bundled test catalog (3 data models) and say so in their report." The two sentences never appear together (17c review M1). |
| Not installed | Warning: "No Splunk_SA_CIM found on initech-prod. Tags and data model mapping will have no effect there." |
| Handoff only | Source line "Entered by Avery on 2026-12-01 (globex-offline has no connection)". [Edit installed version] opens an inline field "Installed CIM version" (`^\d+\.\d+\.\d+$`, error "Use x.y.z, for example 8.5.1."), Save, Cancel. |
| Read failed (connected) | Error pattern inline: "Couldn't read the CIM version from initech-prod." / the reason (for example "The read token can't read apps/local.") / "Fix the read role, then refresh. Or enter the version by hand." [Enter it by hand] |
| Version unknown | "Unknown" (neutral) with "Refresh" or "Edit installed version" |

- **Refresh** (connected, admin): reads the installed version and every data model. Button busy "Refreshing from globex-prod…", then a polite status "Read Splunk_SA_CIM 8.5.1 and 26 data models from globex-prod." The page updates in place; focus stays on the button.

### 2. Local changes (`h2` "Local changes to data models")

Shown for connected environments when the library has the installed version. Handoff only: "Local changes can't be checked: globex-offline has no connection. Runs use the package definitions." Blocked: "Checked once Splunk_SA_CIM 8.6.0 is in the library."

- Summary line first: "1 of 26 data models is modified compared with Splunk_SA_CIM 8.5.1: Authentication. 1 couldn't be compared: Change." or "All 26 data models are the same as Splunk_SA_CIM 8.5.1." Read time: "Read 5 minutes ago".
- Table, caption "Data models in globex-prod compared with Splunk_SA_CIM 8.5.1", rows that are not "Same as package" first, then a "Show 24 unchanged models" disclosure:

| Column | Content |
| --- | --- |
| Data model | Name (links to the library model view for the package side) |
| Result | Status word from the table above |
| Differences | For Modified: [Show differences] disclosure (`aria-expanded`, controls a region labelled "Differences in Authentication"). For Unknown: "Couldn't read this model's definition from globex-prod, so it is never treated as the same (pending Q21)." |

- **Differences region:** the lines from code's comparison, one list item each, as text, grouped under "In globex-prod, not in the package", "In the package, not in globex-prod" and "Changed" when the engine marks them, otherwise one list in the engine's order. Example items: "Dataset All_Authentication: field `src_user_role` added", "Field `action`: expected values add `locked`". No `+` or `-` prefixes, no colour-only marking: each item starts with its change word.
- **Choice** (`fieldset`, legend "CIM checks for runs that target globex-prod use"):
  - ( ) "Package definitions: Splunk_SA_CIM 8.5.1 as uploaded" (default)
  - ( ) "globex-prod's definitions: the package, with globex-prod's versions of Authentication (read 5 minutes ago)"
  - The second option is disabled with the reason "No data model is modified in globex-prod" when no model is Modified (Unknown models never enable it).
  - Admin changes it with [Save choice…], which opens the [Use definitions dialog](copy.md#confirmation-dialogs). Viewers see the radios disabled with "Admin only" and the current value in text.
  - After a Refresh that changes a modified model while "globex-prod's definitions" is chosen: warning "Authentication changed in globex-prod since you chose its definitions. Runs use the new read." (no silent change of the choice).

### 3. Splunk versions and spec bundles (`h2` "Splunk versions")

Table, caption "Splunk versions in initech-prod":

| Splunk version | Nodes | Spec bundle |
| --- | --- | --- |
| 10.4.2 | 3 nodes (sh1, hf1, hf2) | "Missing: key check skipped for runs and deployments on Splunk 10.4.2" (warning) [Upload spec bundle for 10.4.2…] (admin, opens the Spec bundles dialog with the expected version) |

One row per Splunk version among this environment's nodes only. A covered version reads, for example on globex-prod, "10.6.1 · 4 nodes · Collected from lab, 3,412 settings [Open Spec bundles]". Runs for this environment are tested on its sandbox, so the gate checks against the sandbox's version; the target's version is re-checked by the deployment plan (Phase 18). The note under the table says so.

### 4. Sandboxes only: linked production environments (`h2` "CIM versions of linked environments")

On `lab`'s tab. Table: environment (link), its CIM version, match word against lab ("Same as lab" good / "Differs from lab" warning). Primary action **Install a CIM version on lab…**.

### Install on the sandbox (admin)

Reached from: lab's CIM and versions tab (primary action), a production environment's Sandbox tab when the sandbox's CIM version differs ("Install CIM 6.3.0 on lab…", replacing the "Planned (Phase 17c)" line), and the production environment's CIM tab (secondary link "Its sandbox lab runs 8.5.1. [Install CIM 6.3.0 on lab…]").

- From lab's own tab the dialog first asks "Version" (select of library versions, each with "used by" names); from a production environment the version is fixed to that environment's.
- The version must be in the library: otherwise the button is disabled with "Upload Splunk_SA_CIM 8.6.0 first" and a link.
- **The package runs as code on the sandbox** (API change, accepted): the engine needs `confirm_sha256`, the stored SHA-256 the admin compared with Splunkbase's checksum. The dialog shows, after the consequence text: a warning line with an icon, "This package's code runs on the sandbox."; the full SHA-256 with Copy; the Splunkbase page link (new tab, says so); and a required checkbox "This SHA-256 matches the checksum Splunkbase publishes for Splunk_SA_CIM 6.3.0." The confirm button stays disabled until it is ticked, with the visible reason "Tick the checksum box first." linked by `aria-describedby`. **Changing the version in lab's picker unticks the box** (17c review M2): a tick always belongs to the hash on screen.
- Dialog per [copy.md](copy.md#confirmation-dialogs), "Install CIM on sandbox". Busy label on the confirm "Installing CIM 6.3.0 on lab…"; the dialog stays open with progress text until done, then a status "lab now runs Splunk_SA_CIM 6.3.0." and a refresh of the tab. Failure: error pattern in the dialog ("lab was not changed, or the change didn't finish." / reason / "Check lab on Settings, Sandbox Splunk, then try again.").
- While a run is active on lab the engine refuses (assumed, see O5): "lab is running run 3f9a21c0. Install when it finishes."

- **States of the tab:** loading (panel skeletons, `aria-busy`); error per panel (one failing panel never hides the others: partial state); viewer (all values, every action disabled "Admin only").

### Other environment tabs touched

| Tab | Change |
| --- | --- |
| Overview, "Versions" | Replace "The matching CIM library upload: Planned (Phase 17c)." with the CIM status word and one line: "Matches the library" / "Upload Splunk_SA_CIM 8.6.0, the version installed in initech-prod" with a link to the CIM and versions tab |
| Sandbox | Replace the planned line with the install action above when versions differ; when equal: "lab runs the same CIM version." |
| Tab label | "CIM and versions, N problems" (icon plus screen-reader word). Each condition counts once: blocked or not installed (1), a model modified while package definitions are used (1), and each Splunk version without a spec bundle (1 each). initech-prod reads "2 problems" (blocked, no bundle for 10.4.2). Accepted from the build: the count matches the rows the admin will find on the tab. |

---

## Profile review: format check (run workspace)

Changes to `ProfileFindings` and `ProfileReview`. Kept: Profiler actor chip, timestamp example, time zone, field coverage meters, "You changed this" marking, Confirm profile.

- **Format check card**, first in the review, `section` with `h3` "Format check":

Agree (run `8d02aa71`):
```
[ok] Agree
Code detected: Syslog with a CEF payload. The Profiler says the same.
Encoding: UTF-16LE (byte order mark found) · Header lines: none
[Show detection evidence]
```

Disagree (run `5b7e0d14`), waiting tone, never `role="alert"` on load:
```
[hand] Disagree: pick one
Code detected CEF; the Profiler says key=value.         <- the engine's format_disagreement text
Pick the format Splunk should use
( ) CEF - detected by code (confidence 0.92)
      Evidence: 40 of 40 lines start with "CEF:0|"
( ) key=value - the Profiler's answer
```

  - Accepted from the build: no example lines in the card. The engine's format hint carries no sample lines, and the run workspace's raw view already shows them. Follow-up F12 adds a "See the raw lines" link to it.
  - A disagreement **always** requires a pick (API change): Confirm profile is disabled until one radio is chosen, whichever side it is.

  - Radios in a `fieldset` with legend "Pick the format Splunk should use"; neither preselected. The evidence is part of each option's description (`aria-describedby`). The chosen option, when it differs from the Profiler's, gets the "You changed this" marking.
  - Confirm profile stays disabled with the visible reason next to it, linked by `aria-describedby`: "Pick a format in Format check first." Activating it does nothing else.
  - "Show detection evidence": the evidence strings and the confidence, as text.
- **Format details** (definition list, after the card): Format (word from [copy.md](copy.md#log-formats)), Payload format (only for syslog with a payload), Encoding ("UTF-8", "UTF-16LE (byte order mark found)", "Latin-1"), Header lines ("1 header line, never counted as an event", the line shown escaped with a "Header line" tag; CSV, TSV and W3C only).
- **Header lines correction** (API change, accepted; CSV, TSV, W3C, or any run where the Profiler counted header lines): a number field "Header lines", 0 to 10, help "Lines at the top of the file that are never counted as events (0 to 10)."; outside the range "Use a whole number from 0 to 10." (`aria-invalid`) and Confirm profile disabled; a changed value gets "You changed this. The Profiler said 1." Sent as `header_lines` only when changed. Read-only for viewers.
- **Time source** (syslog with a payload only): radio group, legend "Event time comes from", options "The syslog header" and "The payload's own time (`rt=`)", the Profiler's choice preselected with "Profiler's choice" in its label; a change gets "You changed this".
- **Removed:** the "CIM targets" row. Profile review no longer shows or asks about data models (7.16); the choice and its evidence are in the approval report.
- **States:** agree; disagree (Confirm disabled); no hint (older runs: no card, the Format row as today); viewer (card and values read-only, radios disabled, Confirm disabled "Admin only").
- **Engine need:** `POST /runs/<id>/profile` accepts `format` and `time_source` (see [Engine dependencies](#engine-dependencies-and-gaps-for-the-engine-agent)).

## Approval report: Data model selection

Inside the existing `section` "Decisions the agents made" (`h3`), after the timestamp and value decisions: `h4` "Data model selection", anchor `#data-model-selection` (deep link from "Needs you" and the CIM meters).

Order of content (summary first, evidence one click away):

1. **Definitions used** (one line): "Judged with Splunk_SA_CIM 8.5.1 (package definitions, from the library)." Variants: "…8.5.1, modified in globex-prod (Authentication)" (warning); "Judged with the bundled test catalog: no library package for CIM 8.5.1 on lab. Upload it to use every data model." (warning). [Show definition hashes] lists model and hash (`jobs.cim_definitions`).
Report summary (top of the approval report, beside "How it was validated"): when any choice is flagged, one warning line with an icon, "1 data model choice is flagged for you: ips. [Check it]" linking to `#data-model-selection`. The approver sees it on load next to the decision bar, without scrolling (17c review M3).

0. **Unseen-fields flag, shown prominently** (owner request, accepted as built): when `reason_cites_unseen` is true and a chosen model's fit is below `min_fit`, a box with a thick warning border **at the top of the section, before the definitions line**: icon plus "Check this choice before approving", then one item per flagged model, "The choice for ips (Intrusion_Detection) cites fields the fit score could not see. Fit 0.41 is below the minimum 0.50; code allowed it and flags it for you. [Open ips]". This replaces the first item of the flags list in step 3.
2. **Summary sentence**, built by the UI from the data, plain: "The CIM mapper mapped 2 of 3 event categories: traffic to Network_Traffic (All_Traffic), ips to Intrusion_Detection (IDS_Attacks). heartbeat has no CIM model. It rejected Web and Network_Sessions."
3. **Flags**, each a warning line with an icon and words, before the categories so nothing is missed:
   - "The choice for ips cites fields the fit score could not see. Fit 0.41 is below the minimum 0.50; code allowed it and flags it for you." (`reason_cites_unseen`)
   - "Selection was re-run once after the CIM checks." with [Show why] (the failing check evidence).
   - "1 value isn't mapped: `reset` on `action` (12 events)." links to the category's enum table.
4. **One card per category** (`article`, `h5` category name, for example "traffic"):
   - **Chosen model(s):** "Network_Traffic · All_Traffic". Fit meter (`role="meter"`, `aria-valuemin=0`, `aria-valuemax=1`, `aria-valuetext="Fit 0.86, 9 of 10 required fields matched"`), the number shown as text "0.86", plus "9 of 10 required fields matched". Splunk result next to it: "CIM checks passed 14 of 14" (good) or failed (bad). A category with two models shows two such rows.
   - **The CIM mapper's reason**, labelled, as text (the fixture's `<script>` stays text).
   - **Field plan** behind "Show field plan (12 fields)" (`aria-expanded`). Table, caption "Field plan for traffic, Network_Traffic":

| CIM field | Source field | Values that prove it | Value shape | Required |
| --- | --- | --- | --- | --- |
| `dest_port` | `dstport` | `443` (210), `53` (88), `22` (9) | port | Required |
| `user` | Not in the source | | | Required |

     Values: up to 5 monospace chips with event counts when recorded, "+N more". "Not in the source" is a word in the Source field cell, warning tone on required rows.
   - **Value mappings** (always shown when any): table "CIM field · Source values · CIM value · Events": `action` · `deny`, `drop` · `blocked` · 133. **Unmapped values** under it, warning: "`reset` (12 events) isn't mapped to any `action` value."
   - **Fit evidence** behind "Show fit evidence": code's evidence lines as a list ("`dstport`: 96% coverage, shape port"; "Tag `network` produced by category traffic").
   - **Rejected alternatives** (shown, not collapsed; first 3 then "+N more"): table "Data model · Fit · Reason": "Web · Web · 0.22 · No URL-shaped field; `uri` absent."
   - **No CIM model fits:** card with the "No CIM model fits" word, the mapper's `no_fit_reason` as text, "heartbeat is built without CIM mapping: no eventtype or tags for it.", and its rejected alternatives with their fit.
5. **All categories no fit:** the summary says "No CIM model fits these events. This add-on is built without CIM mapping." and the CIM meters in the report summary show "Not mapped" (neutral) rather than 0%.
6. **Runs without a selection** (before Phase 17c, run `0c7731be`): "Data model selection wasn't recorded for this run (built before Phase 17c)." Nothing else.

- **States:** loading with the report; partial (selection present, Splunk results missing for a model: "CIM checks not run for Intrusion_Detection" neutral); viewer identical (no actions in this section).
- The section has no action. Correcting the choice is the planned report-correction feature; no disabled button for it.

## New run sheet: file types and encodings

- File input `accept=".log,.txt,.json,.csv,.tsv,.xml,.gz"`.
- Hint under the field: "JSON, key=value, syslog, CEF, LEEF, CSV, TSV, W3C, XML or plain text. UTF-8, UTF-16 with a byte order mark, or Latin-1. The file is kept exactly as uploaded."
- Upload refusals (error pattern, inline under the field, `aria-describedby`):

| Reason | Message |
| --- | --- |
| encoding not declared or not supported | "This file isn't UTF-8, UTF-16 with a byte order mark, or Latin-1." / "Save it in one of these encodings and upload it again." |
| binary content | Kept from v1 |
| XML with a DTD or entity declarations (if the engine refuses at upload) | "This XML declares a DTD or entities, which Parsemaxxing never reads." / "Remove the DOCTYPE section and upload it again." |
| too large | Kept from v1 |

- Summary box additions, list "Checks for this run": "CIM: Splunk_SA_CIM 8.5.1 on lab (library)"; blocked with `cim.library_required` on: "CIM checks blocked: upload Splunk_SA_CIM 8.6.0. This run will build a parsing-only add-on."; blocked with the fallback: "CIM: Splunk_SA_CIM 8.6.0 isn't in the library, so this run uses the bundled test catalog (3 data models)." (17c review M1); not installed: "CIM: no Splunk_SA_CIM found on lab."; and the settings key check line from Spec bundles.
- **Accepted from the build:** the sheet has no target environment picker yet, so these lines describe the sandbox `lab`, where every run is tested today. They name lab in the text. When Phase 18 adds a target environment, the lines follow the target.

---

## Keyboard and screen-reader paths

| Task | Path |
| --- | --- |
| Upload a missing CIM version | Environments → CIM library tab link → banner button (first focusable in main) → dialog: note is read first (it is the dialog's description, `aria-describedby`) → file → Upload → focus on the result heading → Done returns focus to the trigger |
| Answer "why is CIM blocked for initech-prod?" | Environment page → CIM and versions tab → the status word and the exact message are the first content under `h2` "CIM" |
| Read a model diff | Local changes table → "Show differences" (Enter) → region announced by name; Esc does nothing special (it is not a dialog) |
| Resolve a format disagreement | Profile review → Format check radios (arrow keys) → Tab to Confirm profile, now enabled |
| Read the data model decision | Approval report → "Data model selection" heading (`h4`, in the heading list) → flags → each category `h5` |

## Acceptance

### Acceptance: CIM library, version page, model view

1. As Avery, `/environments/cim-library` lists Missing `8.6.0` first with "Installed in initech-prod", then `8.5.1` and `6.3.0`; the section tabs show "CIM library" with `aria-current="page"`.
2. The upload dialog contains the text "Parsemaxxing never ships, fetches or shares this package" and "6.3.0 or later and below 9.0.0" before any file is chosen; Upload is disabled until a file is chosen.
3. Uploading the test builder's traversal package shows `role="alert"` with "Splunk_SA_CIM wasn't added." and "points outside the package"; a link-member package shows "link or device file"; a 5.3.0 package shows "outside the accepted range"; the list is unchanged after each.
4. Uploading a valid synthetic 8.6.0 package from the Missing row shows "Splunk_SA_CIM 8.6.0 added" and "initech-prod can run CIM work again"; the Missing row becomes Uploaded.
5. `/environments/cim-library/8.5.1` shows the full SHA-256, 26 rows, and "Modified in 1 environment" without the name `globex-prod` in that line.
6. The model whose description is `<img src=x onerror=alert(1)>` renders the text; the page has no `img` element from it and no dialog fires.
7. `/environments/cim-library/8.5.1/models/Authentication?dataset=Failed_Authentication` shows that dataset with `aria-current="true"` in the dataset nav, its constraint, inherited tags labelled "from All_Authentication", and the field table; "+N more" expands expected values.
8. As Riley, upload buttons have `aria-disabled="true"` and the description "Admin only"; no `POST /cim/library` is possible from the UI.

### Acceptance: Spec bundles

1. `/environments/spec-bundles` shows Missing `10.4.2` with "key check skipped" and the names initech-prod and globex-offline, then `10.6.1` "Collected from lab".
2. The upload dialog shows the exact command `tar czf specs.tgz -C $SPLUNK_HOME/etc system/README system/default/props.conf splunk.version` and "Copy command" copies it.
3. A bundle with `splunk.version` 9.4.2 is refused with "not supported"; a bundle for 10.6.1 opened from the 10.4.2 row shows "This bundle is for Splunk 10.6.1; initech-prod runs 10.4.2." before saving.
4. As Riley, Upload spec bundle and Collect from lab are disabled "Admin only".

### Acceptance: CIM and versions tab

1. `/environments/initech-prod/cim` shows, under `h2` "CIM", the exact text "Upload Splunk_SA_CIM 8.6.0, the version installed in initech-prod" and the word "CIM work blocked" with an icon; the tab label includes "2 problems".
2. The same page's Splunk versions table shows 10.4.2 "Missing: key check skipped".
3. `/environments/globex-prod/cim`: "Matches the library"; Local changes lists Authentication "Modified in this environment" and Change "Unknown" with "never treated as the same", before a "Show 24 unchanged models" button; "Show differences" sets `aria-expanded="true"` and reveals "src_user_role" as text with no `+` or `-` line prefixes.
4. Choosing "globex-prod's definitions" and "Save choice…" opens a dialog naming Globex, globex-prod with its kind badge, and Authentication; Cancel has initial focus; confirming sends `PUT /environments/globex-prod/cim` with `{use_modified: true}` and the radio stays on the new value after reload.
5. `/environments/globex-offline/cim` has no Refresh button, says "has no connection", and "Edit installed version" rejects `8.5` with "Use x.y.z".
6. `/environments/globex-offline/sandbox` shows "Install CIM 6.3.0 on lab…"; its dialog names lab as Sandbox, states "No production environment is touched", lists the linked environments globex-prod, initech-prod and globex-offline, shows the full SHA-256 of 6.3.0 and "This package's code runs on the sandbox."; the confirm is disabled until the checksum box is ticked and the POST carries `confirm_sha256`. On lab's tab, ticking the box for 6.3.0 and then picking 8.5.1 leaves the box unticked and the confirm disabled. On initech-prod's Sandbox tab the same action is disabled with "Upload Splunk_SA_CIM 8.6.0 first".
7. During the globex-prod tab, the DOM contains no initech-prod node host names and no other environment's local changes (isolation check as in Phase 17).
8. As Riley, Refresh, Save choice, Edit installed version and Install are `aria-disabled="true"` with "Admin only"; values are readable.

### Acceptance: profile review

1. Run `5b7e0d14`: the "Format check" heading shows "Disagree: pick one" with an icon, both options with their evidence; Confirm profile is disabled with "Pick a format in Format check first."; choosing a radio enables it; the POST body contains `format`.
2. Run `8d02aa71`: "Agree", "UTF-16LE (byte order mark found)", a time source group with "Profiler's choice" on the payload option.
3. No "CIM targets" text on either run.
4. The disagreement text and evidence render as text (a fixture string containing `<b>x</b>` produces no `b` element). (Example lines dropped, see above.)
5. A CSV run shows "Header lines"; `11` shows "Use a whole number from 0 to 10." and disables Confirm profile; `2` sends `header_lines: 2`.

### Acceptance: approval report

1. Run `3f9a21c0`: heading "Data model selection" exists at `#data-model-selection`; the definitions line says "Splunk_SA_CIM 8.5.1 (package definitions, from the library)".
2. The "Check this choice before approving" box, above the definitions line, contains "cites fields the fit score could not see"; the flags list contains "re-run once" and "`reset` … (12 events)" before the first category card.
3. The traffic card's meter has `aria-valuetext` containing "0.86"; the mapper's reason shows `<script>alert(2)</script>` as text with no `script` element added.
4. Rejected alternatives list Web 0.22 and Network_Sessions 0.35 with reasons, without expanding anything.
5. The heartbeat card shows "No CIM model fits" and "built without CIM mapping".
6. "Show field plan" reveals a table with `dest_port` ← `dstport` and the value `443`; `user` reads "Not in the source".
7. Run `a41c9e55`: "Bundled test catalog" (warning) in the definitions line, and "How it was validated" shows "Settings key check" "Skipped".
8. Run `0c7731be`: "Data model selection wasn't recorded for this run".
9. Run `3f9a21c0` at 1280 x 800: "1 data model choice is flagged for you: ips" is in the viewport on load, and its link moves focus to "Data model selection".

### Acceptance: new run sheet

1. The file input's `accept` includes `.xml` and `.tsv`; the hint names the three encodings.
2. With lab blocked on 8.6.0 and `library_required` true, the summary shows "CIM checks blocked: upload Splunk_SA_CIM 8.6.0" and "Settings key check: skipped"; Start run stays enabled. With lab blocked and `library_required` false (engine sends `fallback`), it shows "bundled test catalog" and not "parsing-only". (Target environments: Phase 18.)

Every screen above also passes the standard checks: axe with no serious or critical violations at 1280 px and 1920 px in light and dark; the viewer run.

## Engine dependencies and gaps (for the `engine` agent)

| # | Need | Why | If not provided |
| --- | --- | --- | --- |
| C1 | `GET /cim/library` returns Missing versions (installed in an environment, no upload) with the environment names | The Missing rows and banner | UI derives them from `GET /environments` (`cim_version`), which works for connected and handoff environments alike |
| C2 | `POST /cim/library` and `POST /specs` refusals carry a stable `reason` code plus the member name | Map to the refusal copy without showing raw engine text | UI shows the engine's message as the second line (escaped), first and third lines fixed |
| C3 | `POST /cim/library` accepts an optional `expected_version` (or the UI compares after success) | "This is 8.5.1; initech-prod runs 8.6.0" | UI compares the returned version with the expected one |
| C4 | `GET /environments/{env}/cim` returns per model `result` (`same`, `modified`, `env_only`, `package_only`, `unknown`) and the `compare()` lines | Local changes table | Blocking for the tab |
| C5 | `POST /environments/{env}/cim/install` takes `{version}` when `env` is a sandbox; refuses while a run is active on it | Install from lab's own tab with a version picker | Install only from a production environment's Sandbox tab, version fixed |
| C6 | `POST /runs/{id}/profile` accepts `format` (and `payload_format`) and `time_source` | Resolving a disagreement and confirming the time source | Blocking for the format check |
| C7 | `GET /runs/{id}/report` carries `cim_selection` (per category: models with dataset, fit, required matched count, Splunk result, reason, field plan with values and counts, enum maps, unmapped values with counts, evidence, rejected with fit and reason, no-fit reason), `reason_cites_unseen`, `reselected` with its evidence, the catalog source and version, `cim_definitions`, and the key check result (`checked`, `skipped` with the Splunk version, unknown and deprecated keys) | The report section and "How it was validated" | Blocking for the report section |
| C8 | `GET /specs` returns per bundle the per-file counts and the environments on that version; Missing versions as in C1 | Spec bundles table | UI derives Missing rows from node Splunk versions |
| C9 | Upload refusal reason for XML with a DTD, if the engine refuses at upload rather than at detection | Run sheet message | The run fails at detection with the formats error, shown in the workspace |

## Owner decisions

| # | Decision | Spec assumes |
| --- | --- | --- |
| O1 | Spec bundles under Environments (fourth tab) rather than Knowledge or Settings | Environments → Spec bundles; Knowledge links to it in Phase 20 |
| O2 | Spec bundle match: exact Splunk version (10.4.2) or major.minor (10.4) | Exact version, as `splunk.version` sets it; a 10.4.1 bundle does not cover 10.4.2 |
| O3 | Can a CIM package be downloaded back from the library (by admins, viewers, nobody)? | Nobody: no download link, since the package is Splunkbase content stored only for this install |
| O4 | Re-upload of an existing version with different bytes | Refused, write-once, with both hashes named |
| O5 | Installing CIM on lab while a run is active, and installing an older version on lab that other linked environments don't run | Refused while a run is active; otherwise allowed, with every linked environment named in the confirmation |
| O6 | When to set `cim.library_required` to true | Off until the owner uploads the lab's CIM version; every run that falls back says "Bundled test catalog" in warning tone |
