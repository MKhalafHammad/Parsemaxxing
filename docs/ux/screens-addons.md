# Add-on screens (Phase 17b)

Status: **built in Phase 17b**, reviewed in [reviews/17b.md](reviews/17b.md) (branch `phase-17b-version-control`); the review's accepted deviations are folded in below. Source: design 7.15, D9, 7.19 "Masked regression set", [information-architecture.md](information-architecture.md) row 4, [flows.md F8](flows.md#f8-add-on-versions-find-view-compare-download-revert-roll-forward-phase-17b-per-production-environment-once-phase-18-lands). Where this file and the add-on sections of [screens.md](screens.md) differ, this file wins for Phase 17b; screens.md keeps the Phase 18 target.

What Phase 17b builds: the Add-ons list (replaces v1 `/tas`), the add-on page (where it runs, timeline, lineage tree), the version page (overview, files and file viewer, changelog, download, revert or roll forward on the sandbox `lab`, deprecate and remove deprecation) and the compare page.

What is **planned** and shown as "Planned (Phase 18)", disabled, never as a working control:

| Planned item | Where the UI mentions it |
| --- | --- |
| Compare with installed (`/addons/<app>/compare-installed`) | Version page More menu: "Compare with installed…" disabled, description "Planned (Phase 18)". No route is built; the URL returns the app's not-found page. |
| Revert or deploy to a production environment | Where it runs section: "Production environments appear here when deployments arrive (Phase 18)." The revert dialog says it in its own bullet ("No production environment is touched. Reverting a production environment arrives with deployments (Phase 18).") and does not repeat the Where it runs sentence. The revert dialog's environment is fixed to `lab`. |
| Where it runs per production environment and tier | Where it runs shows only `lab` until Phase 18. |

## Fixture used by this spec and by `web/e2e/addons.spec.ts`

| Add-on | Versions (parent) | State |
| --- | --- | --- |
| `TA-parsemaxxing-acme-fw` | 1.0.0 (none), 1.1.0 (1.0.0), 1.2.0 (1.1.0), 1.3.0 (1.2.0), 1.4.0 (1.3.0) | Latest 1.4.0, made by an update from 1.3.0 on 2026-11-28 (event `updated`, which made it current on `lab`). `lab` was then reverted from 1.4.0 to 1.2.0 on 2026-11-30 and runs 1.2.0. (The engine only updates from the version `lab` runs, so a version registered after the revert would patch 1.2.0, not 1.3.0.) 1.1.0 is deprecated ("Breaks timestamp parsing for Acme FW 7.2 logs"). 1.4.0 has no regression set (reason "secret found"). 1.3.0's `default/props.conf` differs from 1.2.0's in 2 stanzas; 1.4.0 adds `lookups/acme_fw_actions.csv`. `README.txt` in 1.2.0 contains `<script>alert(1)</script>` and `<img src=x onerror=alert(2)>` (escaping check). |
| `TA-parsemaxxing-acme-proxy` | 1.0.0 (none), 1.1.0 (1.0.0), 1.2.0 (1.0.0) | `lab` was reverted from 1.1.0 to 1.0.0, then an update produced 1.2.0 (parent 1.0.0): the lineage tree branches. `lab` runs 1.2.0 (latest). |
| `TA-parsewright-acme-dns` (legacy name) | 1.0.0, 1.0.1 (registered in v1: no approver, no tested package, no changelog) | 1.0.1 integrity failed. 1.0.0 package missing (v1 migration result `missing`). |
| (admin only) `GET /addons/migration` | 1 missing (`TA-parsewright-acme-dns` 1.0.0) | Drives the migration notice on the list. |

Users: `Avery` (admin, login `avery`) and `Riley` (viewer, login `riley`). Times are in UTC in the fixture and shown in the user's zone.

## Rules for every add-on screen

| Rule | How |
| --- | --- |
| Name the add-on and version | Every page title, `h1`, dialog title and status message names the app name (monospace) and the version: "TA-parsemaxxing-acme-fw 1.2.0", never "this version". Page titles follow [accessibility.md](accessibility.md#structure-and-names): "TA-parsemaxxing-acme-fw 1.2.0 · Add-ons · Parsemaxxing". |
| Name the environment | Anything about installation says `lab` and "Sandbox": "Runs on lab", "Revert lab to 1.2.0". |
| Versions are never lost | No screen offers delete, remove or overwrite for a version or a package. The only state change is deprecate and its removal. The revert dialog states "Newer versions are kept" every time. |
| Not filtered by customer | Add-ons are not tied to a customer until deployments exist (Phase 18). Each add-on page shows "Not filtered by customer" next to the title, as Knowledge and Settings do ([information-architecture.md](information-architecture.md)); the context switcher's selection never hides an add-on. |
| Hashes | Every SHA-256 is shown in full, monospace, with a Copy button whose accessible name says which hash ("Copy SHA-256 of TA-parsemaxxing-acme-fw 1.2.0 package"). Never truncated where a user may compare it; an 8-character prefix is allowed only in dense tables, with the full value in the accessible name and on hover. |
| Escaped text only | File contents, changelog text, deprecation reasons and diff rows are rendered as React text nodes. No `dangerouslySetInnerHTML`, no Markdown rendering, no links made from file content. |
| Admin actions for viewers | Revert, roll forward, install, deprecate and remove deprecation are visible to viewers with `aria-disabled="true"` and the description "Admin only" (the convention from Phases 13 to 17). The migration notice is absent for viewers (admin endpoint). Viewers can view, compare and download everything. |
| Integrity on every read | The engine verifies the hash on every read. A 409 `{"error": "integrity failed"}` from any add-on request switches that version into the integrity-failed state on the current screen without a reload. |

## Status words on these screens

Badges are icon plus word plus tone ([copy.md](copy.md#add-on-versions)); never colour alone.

| API value | Badge | Tone | Where |
| --- | --- | --- | --- |
| `current: true` | Runs on lab | good | Timeline row, lineage node, version header, compare pickers |
| version = `latest_version` | Latest | neutral (info) | Same |
| `deprecated` not null | Deprecated | warning | Same, plus the reason on the version page |
| `integrity: failed` | Integrity failed | bad | Same; on the list row only if the engine provides A1 (see the end of this file) |
| `integrity: missing` | Package missing | bad | Same |
| `integrity: ok` or `unchecked` | (no badge) | | Overview says "Verified on last read" or "Checked on every read" |
| `regression: not_stored` or `none` | No regression set | warning | Timeline row and version Overview, with "Updates will need fresh samples" |
| `regression: ready` | (no badge) | | Version Overview: "Masked regression set: stored" |
| `legacy_name: true` | Legacy name | neutral | List row and add-on header, tooltip and description: "Built as TA-parsewright-…; it keeps its name. History, downloads and reverts work as for any add-on." |
| `approved_by: null` | (no badge) | | Text "Registered in v1 (approver not recorded)" |

"Runs on lab" replaces v1's "Current version" column. "Latest" is the highest registered version, which can differ from what runs on `lab` after a revert.

---

## Add-ons list `/addons`

`/tas` returns a permanent redirect (308) to `/addons`, keeping the query string. The sidebar item "Add-ons" points to `/addons` and is active on every `/addons/...` route.

- **Purpose:** every add-on Parsemaxxing registered, its latest version and what runs on `lab`.
- **Primary action:** none (viewing). Each row opens its add-on page. When the list is empty, "New run" (admin).
- **Content, in priority order:**
  1. Header: `h1` "Add-ons", subtitle "Every add-on Parsemaxxing registered. Versions are kept forever." and "Not filtered by customer".
  2. (Admin only, only when the last migration report has `missing` or `mismatch` rows) a warning panel, `role="status"`:
     "**2 versions from v1 aren't in the package store.** Their records are kept, but they can't be viewed, downloaded or installed. Restore the runs folder from a backup, then run `parsemaxxing addons migrate-store` again." Expandable "Show versions" lists add-on, version and result word ("Package missing", "Hash mismatch"), each linking to the version page. No dismiss button: the panel goes when the next report is clean.
  3. Filter row: text filter "Filter by add-on or sourcetype" (client-side, matches app, vendor, product, sourcetype), vendor select ("All vendors" plus vendors present). Filters live in the URL (`?q=&vendor=`).
  4. Table, caption "Add-ons" (visually hidden), sorted by `updated_at` newest first:

| Column | Content |
| --- | --- |
| Add-on | App name as a link to `/addons/<app>` (monospace), below it "Acme · fw" (vendor · product). Legacy name badge when `legacy_name`. |
| Sourcetype | Monospace |
| Runs on lab | `current_version`, or "Not installed" (neutral) when null |
| Latest | `latest_version`; when it differs from `current_version`: "1.4.0 · lab runs an older version" (warning icon plus words) |
| Versions | Count, "5 versions" |
| Updated | Relative time, absolute on hover and in the accessible name |

- **States:**

| State | What the user sees |
| --- | --- |
| Loading | Table skeleton with 3 rows and "Loading add-ons…" in a `role="status"` region; no layout shift when rows arrive. |
| Empty, admin | [copy.md](copy.md#empty-states): "No add-ons yet. An add-on appears here when you approve a run." [New run] |
| Empty, viewer | "No add-ons yet." |
| Filtered empty | "No add-ons match these filters." [Clear filters] |
| Error | Error pattern with fixed words (never the engine's raw text): "Couldn't load add-ons." / "The engine could not be reached." (or, when the engine answered with a status, "The engine returned an error.") / "Try again in a moment." [Try again], with the request id when there is one. |

- **Viewer:** same table; no migration panel; empty state without the button.
- **Changes from v1:** route `/addons` (was `/tas`); "Current version" becomes "Runs on lab"; "All versions" list becomes a count plus the add-on page; subtitle no longer says "promoted".
- **Acceptance:**
  1. `GET /tas` and `/tas?q=fw` redirect permanently to `/addons` and `/addons?q=fw`.
  2. With the fixture, three rows; `TA-parsemaxxing-acme-fw` shows Runs on lab `1.2.0` and Latest "1.4.0 · lab runs an older version"; `TA-parsewright-acme-dns` shows the "Legacy name" badge.
  3. Typing `proxy` in the filter leaves one row and sets `?q=proxy`; reloading keeps it.
  4. As Avery the migration panel names `TA-parsewright-acme-dns` 1.0.0 "Package missing"; as Riley it is absent and no request to `/addons/migration` is made.
  5. With an empty fixture, admin sees "New run", viewer does not.

---

## Add-on page `/addons/[app]`

- **Purpose:** what runs on `lab`, and every version of this add-on with how they relate.
- **Primary action:** Compare versions (everyone). Disabled with "Needs two versions" when there is one version.
- **Header:** breadcrumb "Add-ons / TA-parsemaxxing-acme-fw"; `h1` app name (monospace); line "Acme · fw · sourcetype `acme:fw`"; Legacy name badge; summary "Runs on lab: 1.2.0 · Latest: 1.4.0 · 5 versions"; "Not filtered by customer".
- **Content, in priority order:**

1. **Where it runs** (`h2`). A table with one row in 17b:

| Environment | Kind | Version | Since | Action (admin) |
| --- | --- | --- | --- | --- |
| lab | Sandbox · Standalone | 1.2.0 | 2026-11-30, reverted by Avery | "Newer version available: 1.4.0" (warning) with [Roll lab forward to 1.4.0…] |

   - When `lab` runs the latest version: Action cell says "Up to date" and no button.
   - When nothing runs on `lab`: Version "Not installed", button [Install 1.4.0 on lab…].
   - Below the table: "Production environments appear here when deployments arrive (Phase 18)."
   - "Since" comes from the latest `reverted`, `rolled_back` or registration event for the current version.

2. **Versions** (`h2`) with a two-button view switch "Timeline" / "Lineage tree" (`aria-pressed`), state in the URL (`?view=lineage`).

   **Timeline** (default), newest first, an ordered list (`ol`, label "Versions of TA-parsemaxxing-acme-fw, newest first"). Each version item:
   ```
   1.4.0   [Latest] [No regression set]
   Approved by Avery · 2026-11-28 · from run 7c21d9e0 · patches 1.3.0
   Adds an action lookup; changes 3 settings in props.conf.           (changelog summary, 1 line)
   [View 1.4.0]  [Compare with 1.3.0]  [Download 1.4.0]
   ```
   Events sit between versions at their time, as a smaller line with an icon and words, never colour alone:
   - `reverted` to an older version: "lab reverted to 1.2.0 by Avery · 2026-11-30"
   - `reverted` to a newer version: "lab rolled forward to 1.4.0 by Avery"
   - `rolled_back` (v1 history): "lab rolled back to 1.1.0 (v1 command)"
   - `deprecated` / `undeprecated`: "1.1.0 deprecated by Avery: Breaks timestamp parsing for Acme FW 7.2 logs" / "Deprecation of 1.1.0 removed by Avery: <reason>"
   - `integrity_failed`: "Integrity check failed for 1.0.1 (promoted package)" (bad tone)
   Other events (`stored`, `store_migration`, `downloaded`) are not shown here; downloads are in the audit log.
   v1 versions show "Registered in v1 (approver not recorded)" in place of "Approved by". The first version's "patches" part reads "first version". Integrity failed and Package missing versions keep View (the version page explains) but Download and Compare are disabled with the badge word as their description.

   **Lineage tree**: `role="tree"`, label "Lineage of TA-parsemaxxing-acme-fw". Root nodes are versions without a parent; children are versions whose `parent_version` is that node, ordered by version. Each node: "1.2.0" plus its badges as text ("1.2.0, Runs on lab, Latest"). Built as a flat list of `treeitem`s with `aria-level`, `aria-setsize` and `aria-posinset` (no nested groups), every node always expanded: no collapse in 17b. Up and Down move, Right goes to the first child, Left to the parent, Home and End jump. Enter or a click opens the version page. A revert followed by an update shows as a branch (fixture: acme-proxy 1.0.0 with children 1.1.0 and 1.2.0) with a one-line note under the tree: "A branch means an update was made from an older version, usually after a revert. Every branch is kept."

- **States:**

| State | What the user sees |
| --- | --- |
| Loading | Header skeleton plus "Loading TA-parsemaxxing-acme-fw…" (`role="status"`) |
| Unknown add-on (404) | `h1` "Add-on not found", "No add-on named TA-parsemaxxing-acme-xx is registered." [Open Add-ons]. The app name in the message is escaped text. |
| One version | Compare versions disabled ("Needs two versions"); lineage tree has one node |
| Some versions integrity failed or missing | Their rows carry the badge; the rest of the page works |
| Error | Error pattern with [Try again] |

- **Viewer:** everything visible; [Roll lab forward to 1.4.0…] and [Install … on lab…] are `aria-disabled` with "Admin only".
- **Acceptance:**
  1. `/addons/TA-parsemaxxing-acme-fw`: Where it runs has one row `lab`, version `1.2.0`, "Newer version available: 1.4.0", and the text "Production environments appear here when deployments arrive (Phase 18)".
  2. Timeline order, newest first by time, is (revert event "lab reverted to 1.2.0 by Avery · 2026-11-30"), 1.4.0, (deprecation event), 1.3.0, 1.2.0, 1.1.0, 1.0.0; 1.1.0 shows "Deprecated", 1.4.0 shows "Latest" and "No regression set", 1.2.0 shows "Runs on lab".
  3. From this page, the 1.2.0 to 1.4.0 compare is reachable in 3 interactions or fewer (Compare versions, set From to 1.2.0) and the page already shows what `lab` runs.
  4. `?view=lineage` on acme-proxy shows a tree where node 1.0.0 has two children, 1.1.0 and 1.2.0; arrow keys move between nodes; Enter on 1.2.0 opens `/addons/TA-parsemaxxing-acme-proxy/versions/1.2.0`.
  5. As Riley, "Roll lab forward to 1.4.0…" has `aria-disabled="true"` and the description "Admin only"; activating it sends no request.
  6. `/addons/TA-parsemaxxing-acme-xx` shows "Add-on not found" and a link to Add-ons.

---

## Version page `/addons/[app]/versions/[v]`

- **Purpose:** everything about one immutable version: what it is, its files, how to get it, and (admin) put it on `lab`.
- **Primary action:** Download package (everyone). Admin secondary: the `lab` action below. One primary button only.
- **Header:**
  - Breadcrumb "Add-ons / TA-parsemaxxing-acme-fw / 1.2.0"; `h1` "TA-parsemaxxing-acme-fw 1.2.0"; badges.
  - Line: "Approved by Avery on 2026-11-20 · from run 3f9a21c0 · patches 1.1.0" (links on the run and the parent).
  - Buttons: [Download package] (primary), the `lab` action (secondary, admin), [Compare with…] (secondary), More menu.
  - The `lab` action label depends on what `lab` runs (by version order):

| `lab` runs | Label | Dialog |
| --- | --- | --- |
| a newer version | Revert lab to this version… | Revert |
| an older version | Roll lab forward to this version… | Roll forward |
| this version | (no button) text "Runs on lab now" | |
| nothing | Install on lab… | Install (same as roll forward, title "Install … on lab?") |

  - More menu (a disclosure, not an ARIA menu: a button with `aria-expanded` that shows a panel of ordinary buttons in Tab order; Escape closes it and returns focus to More; a click outside or focus leaving closes it): "Compare with installed…" (disabled, "Planned (Phase 18)"), "Download tested package", "Download SHA256SUMS", "Deprecate…" or "Remove deprecation…" (admin; viewer sees it disabled with "Admin only").
- **Banners** (under the header, above the tabs; more than one can show, worst first):

| Condition | Banner | Role | Effect |
| --- | --- | --- | --- |
| Integrity failed | "**The stored package for 1.0.1 failed its hash check.** Its bytes no longer match the SHA-256 recorded when it was approved, so Parsemaxxing won't show, download or install it. An admin has been alerted. Admin: [Open Security health]" | `alert` | Files tab, downloads, compare and the `lab` action disabled with "Integrity failed" as description. Overview still shows the recorded metadata and hashes. |
| Package missing | "**The package for 1.0.0 isn't in the package store.** The record is kept but the package was not found when moving from v1. Restore the runs folder from a backup and run `parsemaxxing addons migrate-store`." (the command line for admins only; viewers read "Ask an admin to restore it.") | `alert` | Same disabled set as integrity failed |
| Deprecated | "**1.1.0 is deprecated.** Breaks timestamp parsing for Acme FW 7.2 logs. Deprecated by Avery on 2026-11-25. You can still view, compare and download it; installing it needs a typed confirmation." | `status` | `lab` action stays enabled; its dialog asks for the version typed |
| Legacy name | "This add-on keeps its v1 name TA-parsewright-acme-dns. Moving to the new prefix would make a new add-on at 1.0.0." | none (note) | none |

- **Tabs** (ARIA tabs pattern, arrow keys; selected tab in the URL `?tab=overview|files|changelog`; `?file=` implies Files): **Overview · Files · Changelog**.

### Overview tab

A description list, in this order:

| Term | Value |
| --- | --- |
| Package SHA-256 | Full hash, monospace, Copy. Below: "Verified on last read" or "Checked on every read" |
| Tested package SHA-256 | Full hash and Copy, plus "The package that passed the sandbox checks under its test name (`__test_<run>`)." v1 versions: "Not stored (registered in v1)" |
| Approved | "Avery, 2026-11-20 14:02 UTC" or "Registered in v1 (approver not recorded)" |
| Run | Link to `/runs/<id>` |
| Lineage | Chain from the root, each a link: "1.0.0 → 1.1.0 → 1.2.0". "Patched by: 1.3.0" (children, links) or "No later version patches it" |
| Masked regression set | "Stored. Updates re-test against these masked samples." / "Not stored: secret found. Updates will need fresh samples." (reason word from the API) / "None (registered in v1)" |
| Runs on lab | "Yes, since 2026-11-30" or "No (lab runs 1.4.0)" |
| Deprecation | Reason, by, at; or the row is omitted |

### Files tab

```
Files (6)                      | default/props.conf   2.1 KB   SHA-256 5e3c… [Copy]
v default                      | +--------------------------------------------------+
    app.conf                   | | props.conf                     [Explain settings]|
    props.conf      (selected) | | [acme:fw]                                        |
    transforms.conf            | | TIME_PREFIX = ^                                  |
v lookups                      | | ...                                              |
    acme_fw_actions.csv        | +--------------------------------------------------+
v metadata                     |
    default.meta               |
README.txt                     |
```

- **File tree:** `role="tree"`, label "Files in TA-parsemaxxing-acme-fw 1.2.0", built only from the version's file list (the allowlisted files). Folders always expanded (the same flat tree as the lineage tree, no collapse; folders are not selectable). Each item shows the path segment and size; accessible name includes the full path and size ("default/props.conf, 2.1 KB"). Selecting a file sets `?file=<path>` (URL replace, so Back leaves the page rather than stepping through files) and loads it.
- **Default file:** `default/props.conf` when present, else the first file. With `?file=`, that file.
- **Viewer** (right pane, a `region` labelled with the path and line count, "default/props.conf, 42 lines", focusable, scrolls in its own box): header with path, size, file SHA-256 and Copy. Then by `kind`:

| Kind | Rendering |
| --- | --- |
| `conf` | The run workspace's editor-style conf pane (`components/run/config-view.tsx`), with "Explain settings" (`aria-pressed`). Line numbers. |
| `csv` | A table with the first row as column headers, caption "acme_fw_actions.csv, 12 rows". Toggle "Show as text" shows the raw text. |
| `text` | Monospace, escaped, line numbers, wrapping toggle "Wrap lines". |
| `binary: true` | "Binary file, not shown. 12 KB, SHA-256 … Download the package to inspect it." [Download package] |

- **Display cap:** more than 2,000 lines shows the first 2,000 and "Showing the first 2,000 lines of 9,100. [Download package]". A file the engine refuses for size: "default/props.conf is larger than the 1 MB viewer limit and isn't shown. [Download package]".
- **File not in the list:** if `?file=` does not exactly match a path in the version's file list (including `../`, absolute paths, encoded `%2e%2e`, or a path from another version), the UI sends **no** file request and shows, in the viewer pane: "default/missing.conf isn't a file in TA-parsemaxxing-acme-fw 1.2.0. Pick a file from the list." The path is shown as escaped text. The tree stays usable. A 404 from the engine for a listed file shows the same message.
- **File loading:** "Loading default/props.conf…" in the pane (`role="status"`); the tree stays interactive.
- **Integrity failed during a file read (409):** the page switches to the integrity-failed banner; the pane says "Not shown: the package failed its hash check."

### Changelog tab

- Renders `changelog` as escaped text: `summary` as a paragraph, then changed settings if present as a table (file, stanza, setting, change word). A build's first version reads "First version."
- v1 versions (null): "No changelog (registered in v1)." with [Compare with 1.1.0] (the parent or previous version).
- Always ends with [Compare with 1.1.0] linking to `/addons/<app>/compare?from=<parent>&to=<v>`.

### Download

- **Download package** downloads `GET .../download?package=promoted` as `TA-parsemaxxing-acme-fw-1.2.0.tgz` through the web proxy (binary stream, no buffering into JSON). **Download tested package** uses `package=tested` (`…-1.2.0-tested.tgz`); for v1 versions without one it is disabled with "Not stored (registered in v1)". **Download SHA256SUMS** downloads the `sha256sums` text.
- Next to the Download button, a short line always visible: "SHA-256 5e3c…a91f (full value in Overview). Check after download: `sha256sum -c SHA256SUMS`." and "Downloads are recorded in the audit log with your name, the version and the hash."
- After a download starts: `role="status"` "Downloading TA-parsemaxxing-acme-fw-1.2.0.tgz". If the `X-Parsemaxxing-SHA256` header differs from the version's recorded SHA-256, the UI shows the integrity-failed banner instead of keeping silent.
- Errors: 409 integrity failed (banner, as above); network: error pattern with [Try again].

### Revert, roll forward and install on `lab` (admin)

All three call `POST /addons/{app}/versions/{v}/revert` with `{"environment": "lab"}` (plus `"confirm": "<v>"` for a deprecated version). The install happens now; there is no deployment or approval step on the sandbox in 17b.

**Revert dialog** (lab runs a newer version):

```
Revert lab to TA-parsemaxxing-acme-fw 1.2.0?

[Sandbox] lab · Standalone · not a production environment

- lab runs 1.4.0 now. This installs 1.2.0's stored package on lab now.
- **Newer versions are kept.** 1.3.0 and 1.4.0 stay in the registry; you can roll lab forward to them at any time.
- Index-time changes affect only data indexed after the revert.
- No production environment is touched. Reverting a production environment arrives with deployments (Phase 18).

Package SHA-256
5e3c…(full)…a91f                                                      [Copy]

                                           [Cancel]   [Revert lab to 1.2.0]
```

- The "Newer versions are kept" line names every version above the target that exists (from the versions list), not a fixed text.
- **Roll forward dialog:** title "Roll lab forward to TA-parsemaxxing-acme-fw 1.4.0?"; lines "lab runs 1.2.0 now. This installs 1.4.0's stored package on lab now.", "**All versions are kept.** 1.2.0 stays in the registry; you can revert to it again.", the index-time line and the production line; confirm "Roll lab forward to 1.4.0".
- **Install dialog** (nothing on lab): title "Install TA-parsemaxxing-acme-fw 1.4.0 on lab?"; confirm "Install 1.4.0 on lab".
- **Deprecated target:** an extra block above the hash: "1.1.0 is deprecated: Breaks timestamp parsing for Acme FW 7.2 logs." then a field "Type 1.1.0 to confirm" (case-sensitive, exact). Until it matches, the confirm button is `aria-disabled="true"` (it stays focusable), looks disabled (the same dimmed style as other unavailable controls), is described by the field's label, and activating it sends nothing and moves focus to the field.
- Buttons: Cancel has initial focus; the confirm button is the standard primary variant (sandbox, not the production variant). `Esc` closes; focus returns to the trigger.
- **Progress:** after confirm, the dialog stays open, the confirm button reads "Reverting lab…" (or "Rolling lab forward…", "Installing on lab…") and is disabled, with `role="status"` text. Cancel is disabled while the request runs.
- **Success:** the dialog closes; a `role="status"` message: "lab runs TA-parsemaxxing-acme-fw 1.2.0. Newer versions are kept." The header, Where it runs, badges and timeline refresh (the new event appears). Focus returns to the `h1`.
- **Errors** (inside the dialog, `role="alert"`, error pattern, dialog stays open):

| Engine answer | What happened / why / what to do |
| --- | --- |
| 409 integrity failed | "lab was not changed." / "The stored package for 1.2.0 failed its hash check." / "An admin has been alerted. Open Security health." [Open Security health]. The page switches to the integrity-failed state when the dialog closes. |
| 409 deprecated without confirm | "lab was not changed." / "1.1.0 is deprecated and needs its version typed." / "Type 1.1.0 and try again." (focus moves to the field) |
| 409 production (not reachable from the UI) | Shown verbatim from the engine's error text, escaped |
| 409 package missing | "lab was not changed." / "The package for 1.0.0 isn't in the package store." / "Pick another version, or restore it (see the banner)." |
| `lab` unreachable or install failed (5xx) | "lab was not changed, or the change didn't finish." / "Parsemaxxing couldn't reach the sandbox Splunk." / "Check Settings, Sandbox Splunk, then try again." [Open Sandbox Splunk settings]. The page reloads what lab runs when the dialog closes. |
| 403 | "You can't change lab." / "Only admins can revert or install versions." / "Ask an admin." |

### Deprecate and remove deprecation (admin)

- **Deprecate dialog:** title "Deprecate TA-parsemaxxing-acme-fw 1.1.0?"; body "It stays viewable, downloadable and comparable. Installing it will need its version typed. Nothing is deleted." When lab runs it: "lab runs 1.1.0 now; it keeps running." Field "Reason (required)", multi-line, visible label, help "Shown to everyone on this version's page and in its history." Confirm "Deprecate 1.1.0", disabled until the reason has non-space text. No typed confirmation.
- **Remove deprecation dialog:** title "Remove the deprecation of TA-parsemaxxing-acme-fw 1.1.0?"; body "It becomes a normal version again. The deprecation stays in its history." Field "Reason (required)". Confirm "Remove deprecation". (API: `POST .../undeprecate`.)
- Both: Cancel initial focus; on success `role="status"` "1.1.0 is deprecated." / "1.1.0 is no longer deprecated.", the banner and badges update, the timeline gains the event. Errors (validation from the engine shown under the field, linked by `aria-describedby`; others in the dialog with the error pattern).

### Version page states

| State | What the user sees |
| --- | --- |
| Loading | Header skeleton, "Loading TA-parsemaxxing-acme-fw 1.2.0…" (`role="status"`) |
| Unknown version (404) | `h1` "Version not found", "TA-parsemaxxing-acme-fw has no version 9.9.9." [Open TA-parsemaxxing-acme-fw] |
| Integrity failed, Package missing, Deprecated | Banners above |
| Viewer | Everything visible and downloadable; the `lab` action and Deprecate or Remove deprecation `aria-disabled` with "Admin only"; Security health link absent (admin page) |
| Error | Error pattern with [Try again] |

### Version page acceptance

1. `/addons/TA-parsemaxxing-acme-fw/versions/1.3.0?file=default/props.conf` opens on the Files tab with `default/props.conf` selected in the tree and its contents in the conf pane.
2. `README.txt` of 1.2.0 shows the literal text `<script>alert(1)</script>` and `<img src=x onerror=alert(2)>`; no dialog fires and the viewer pane contains no `script` or `img` element.
3. `?file=../../etc/passwd`, `?file=/etc/passwd`, `?file=%2e%2e%2fapp.conf` and `?file=default/missing.conf` each show "isn't a file in TA-parsemaxxing-acme-fw 1.3.0" and **no** request to `.../files/` is made (Playwright request listener).
4. Download package as Riley (viewer) saves `TA-parsemaxxing-acme-fw-1.3.0.tgz`; the full SHA-256 is visible on the page before the click; "Download SHA256SUMS" returns text whose line ends with `TA-parsemaxxing-acme-fw-1.3.0.tgz`.
5. As Avery on 1.4.0 (lab runs 1.2.0), the button reads "Roll lab forward to this version…"; on 1.1.0 it reads "Revert lab to this version…"; on 1.2.0 the text "Runs on lab now" shows and no button.
6. The revert dialog for 1.1.0 contains "Newer versions are kept", names 1.2.0, 1.3.0 and 1.4.0, contains "lab" and "Sandbox", shows the full SHA-256, has initial focus on Cancel, and keeps "Revert lab to 1.1.0" disabled until `1.1.0` is typed (deprecated); the request body is `{"environment":"lab","confirm":"1.1.0"}`.
7. After a successful revert to 1.1.0, "Runs on lab" moves to 1.1.0 and "Download 1.4.0" still works (newer versions remain downloadable).
8. A 409 `integrity failed` on `.../revert` shows "lab was not changed." in a `role="alert"` and the page then shows the integrity-failed banner.
9. `TA-parsewright-acme-dns` 1.0.1 shows the integrity-failed banner; Download, Compare with…, Files and the `lab` action are disabled; Overview still shows the recorded SHA-256. 1.0.0 shows the Package missing banner.
10. As Riley: the `lab` action and Deprecate… are `aria-disabled="true"` with "Admin only"; "Compare with installed…" is disabled with "Planned (Phase 18)" for everyone.
11. Deprecate 1.3.0 with reason "Test": the request is `POST .../1.3.0/deprecate {"reason":"Test"}`, then the Deprecated badge and banner show the reason; Remove deprecation sends `POST .../undeprecate`.

---

## Compare `/addons/[app]/compare?from=&to=&file=`

- **Purpose:** show exactly what changed between any two versions, in either order, adjacent or not, across a revert.
- **Primary action:** none (viewing). Main secondary: [Copy link].
- **Header:** breadcrumb "Add-ons / TA-parsemaxxing-acme-fw / Compare"; `h1` "Compare TA-parsemaxxing-acme-fw 1.2.0 and 1.4.0" (updates with the pickers; page title too).
- **Controls:** two selects "From" and "To" listing every version newest first with badges as text ("1.2.0 · Runs on lab", "1.1.0 · Deprecated", "1.0.1 · Integrity failed"); [Swap] (accessible name "Swap from and to"); [Copy link] (status "Link copied"); "Download 1.2.0" and "Download 1.4.0" links. Every change updates the URL (`router.replace`) and keeps `file=` when that file exists in the new result, else drops it. The engine returns every file of both versions in one compare response; the file list and the selected file are picked in the browser, so selecting a file sends no request.
- **Defaults:** missing `to` = latest; missing `from` = `to`'s parent, else the version just before it. Entry points: add-on page "Compare versions" (previous to latest), timeline "Compare with 1.3.0" (parent to this), version page "Compare with…" (parent to this, From focused).
- **Content, in priority order:**
  1. **Summary** (a paragraph, `role="status"` after each change): "From 1.2.0 to 1.4.0: 2 files changed, 1 added, 0 removed. props.conf: 2 stanzas changed, 4 settings added." When `from` is newer than `to`: a note "Showing changes from the newer version 1.4.0 back to the older 1.2.0." When a `reverted` event's target is one of the two versions and its source lies between them (inclusive, by version order): "lab was reverted from 1.4.0 to 1.2.0 on 2026-11-30." Keyed on versions, not creation times, because a revert always happens after both versions exist.
  2. **Files** (a list, label "Files compared"): each file with status icon plus word (Added, Removed, Changed) and its path; unchanged files collapsed under "Show 4 unchanged files". The selected file is `aria-current="true"`. Selecting sets `file=`.
  3. **Settings** for a selected `.conf` file (`h3` "Settings in default/props.conf"): table with columns Stanza, Setting, From (1.2.0), To (1.4.0), Change (word: Added, Removed, Changed). Values monospace, escaped; empty side shows "not set". When no setting changed but the text did (comments, order): "No setting changed; only comments or order differ."
  4. **Text side by side** (`h3` "Text of default/props.conf"): a table in its own focusable scrolling region (label "default/props.conf, 1.2.0 and 1.4.0 side by side"), columns: line number and text for From, line number and text for To. Changed rows have a tint, an icon in the gutter and a visually hidden word ("Added", "Removed", "Changed"); unchanged runs longer than 6 rows collapse to "Show 24 unchanged lines" (a button). **No `+`, `-` or `@@` markers** anywhere in the text cells. Added files show only the To side; removed only the From side.
  5. Binary or non-UTF-8 file: "Binary or non-text file: changed. Contents are not compared. Download both packages to inspect them."
  6. Below everything: "Compare with what an environment runs: Planned (Phase 18)."

- **States:**

| State | What the user sees |
| --- | --- |
| Loading | Controls stay usable; "Comparing 1.2.0 and 1.4.0…" (`role="status"`) |
| Same version twice | "Pick two different versions." No compare request is sent. |
| Unknown version in the URL | "TA-parsemaxxing-acme-fw has no version 9.9.9. Pick a version." The picker shows "Pick a version" |
| Only one version | "Needs two versions. TA-parsemaxxing-acme-fw has only 1.0.0." [Open TA-parsemaxxing-acme-fw] |
| No differences | "1.2.0 and 1.2.1 have identical files." (possible if two versions share content) |
| `file=` not in the result | Summary and file list show; the pane says "default/missing.conf isn't in either version." |
| A side failed integrity (409) | Error pattern: "Couldn't compare these versions." / "The stored package for 1.0.1 failed its hash check." / "Pick another version. An admin has been alerted." |
| Package missing | Same pattern with "The package for 1.0.0 isn't in the package store." |
| Error | Error pattern with [Try again] |

- **Viewer:** identical to admin (no admin actions on this page).
- **Acceptance:**
  1. `/addons/TA-parsemaxxing-acme-fw/compare?from=1.2.0&to=1.4.0&file=default/props.conf` shows the summary, `default/props.conf` selected, the settings table with 2 changed stanzas, and the side-by-side text.
  2. Swap turns the URL into `from=1.4.0&to=1.2.0&file=default/props.conf` and shows the "newer version 1.4.0 back to the older 1.2.0" note; Added rows become Removed.
  3. No text cell in the side-by-side table starts with `+` or `-` added by the UI, and the page contains no `@@`.
  4. Comparing 1.2.0 with 1.4.0 lists `lookups/acme_fw_actions.csv` as Added.
  5. The note "lab was reverted from 1.4.0 to 1.2.0 on 2026-11-30" shows for 1.2.0 and 1.4.0 on acme-fw, in either order, and not for 1.0.0 and 1.1.0.
  6. `from=1.3.0&to=1.3.0` shows "Pick two different versions." and sends no compare request.
  7. Copy link puts the current URL on the clipboard and announces "Link copied".

---

## Keyboard and screen reader paths

| Flow | Path (keyboard only) |
| --- | --- |
| Find and view a file | Sidebar "Add-ons" → table row link → Tab to timeline "View 1.2.0" → Enter → Arrow right to Files tab → Tab into the tree → arrows to `default/props.conf` → Enter → Tab into the viewer region (scrolls with arrows) |
| Compare 1.2.0 and 1.4.0 | Add-on page "Compare versions" → From select → choose 1.2.0 → Tab to the file list → Enter on `default/props.conf` → Tab to the settings table |
| Revert lab | Version page → Tab to "Revert lab to this version…" → Enter → dialog (focus on Cancel) → Tab to the typed field when deprecated → Tab to confirm → Enter → status message read, focus on `h1` |
| Deprecate | More (Enter opens the panel) → Tab to "Deprecate…" → dialog (focus on Cancel) → Tab to the reason field → type → Tab to "Deprecate 1.1.0" → Enter |

Rules from [accessibility.md](accessibility.md) apply: one `h1`, focus to the `h1` on navigation, trees and tabs with arrow keys, dialogs trap focus and return it, status messages in `role="status"`, blocking errors in `role="alert"`, 24 px targets, sticky headers never hide the focused element (review 17 blocking 1 applies to the version header if it is sticky), code and diff panes scroll in their own labelled region, no horizontal page scroll at 320 px except those regions. Badges are icon plus word. The side-by-side table at widths under 1024 px stays two columns inside its scrolling region (no stacking that breaks row alignment).

Manual screen reader pass for this phase (recorded in `reviews/17b.md`): revert dialog, file tree and viewer, compare table.

## Masked regression set on the approval report (run workspace)

Specified after the build (review 17b accepted it as built). The approver sees, before approving, the masked sample set that will be kept with the version for update tests (design 7.19).

- **Where:** a section `h3` "Masked regression set" in the approval report, after the final configuration and before the decision bar. Data from `GET /runs/<job>/masked-regression`; a 404 (a run from before masked sets) hides the section.
- **Stored (`ready`):** "Approving also keeps this masked sample set with the version for future update tests. Check that no real names, hosts or secrets remain." Then the set's full SHA-256 with "Copy SHA-256 of the masked regression set", and the lines in a focusable `region` labelled "Masked sample lines, 200 of 300", line numbers, escaped text, its own scroll. When the engine sends fewer lines than `line_count`: "Showing the first 200 of 300 lines."
- **Not stored:** warning icon plus "No masked sample set will be kept: secret found. Updates will need fresh samples." (reason word from the engine).
- **Error:** error pattern in `role="alert"`: "Couldn't load the masked regression set." / the engine's reason / "Reload the report to try again."
- **Acceptance:** with `MASKED`, the section shows the hash, both lines as text (the `<script>` in a line is text, no element), and the region's name; with `not_stored` the reason shows.

## Engine dependencies and gaps (for the `engine` agent)

| # | Need | Why | If not provided |
| --- | --- | --- | --- |
| A1 | `GET /addons` carries an attention flag per add-on (any version `integrity: failed` or `missing`) | So the list shows "Integrity failed" on the row and a viewer sees it in 5 seconds | The list shows no integrity marker; the "Needs you" item "Integrity failed" (information-architecture.md) and the add-on page carry it. Acceptable for 17b. |
| A2 | Revert success response includes the new `current_version` | To refresh without a second request | The UI refetches `/addons/{app}/versions` after success |
| A3 | Engine error texts for 409 production and 409 deprecated without confirm match the contract | Shown in the dialog | UI maps by status and `error` field |
