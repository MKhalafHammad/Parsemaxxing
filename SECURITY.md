# Security policy

## Reporting a vulnerability

Please report vulnerabilities **privately**, not in a public issue, pull request or discussion.

1. Go to the repository's **Security** tab and choose **Report a vulnerability** (GitHub private vulnerability reporting).
2. Describe the issue, the affected component (engine, web, Docker setup, CI), steps to reproduce and the impact you expect.
3. Use synthetic data in your report. Do not include real secrets, real logs, real hostnames or IP addresses.

You can expect an acknowledgement within 5 working days and an update on the fix within 14 days. Please give us a reasonable time to fix the issue before disclosing it publicly.

## Supported versions

Parsemaxxing v2 is under development and has no 2.0.0 release yet. Only the latest commit on the `main` branch is supported; fixes are not backported to v1.0.0 (released as Parsewright) or to pre-release tags.

| Version | Supported |
| --- | --- |
| `main` (latest) | Yes |
| v1.0.0 (Parsewright) and older | No |

## Never post secrets or real logs

- Never open a public issue, pull request or discussion containing API keys, Splunk tokens, passwords, `.env` contents, or real production logs.
- If you accidentally posted a secret, rotate it immediately, then report it privately as above so the content can be removed.
- Reproduce problems with the synthetic generator's logs, not with real data.

## How the project protects secrets

- `.env` is git-ignored; `.env.example` holds placeholders only.
- gitleaks runs on every commit (pre-commit) and over the full git history in CI.
- At runtime, the LLM key and the Splunk tokens can be kept in an encrypted vault (AES-256-GCM under a key-encryption key in a Docker secret, `secrets/pmx_kek`); `docs/setup.md` says how to back up that key. Database backups are encrypted with `age`.
- Passwords are stored as Argon2id hashes; sessions, API tokens (`pmxt_...`), recovery codes and the setup token only as SHA-256 hashes; TOTP secrets only in the vault. No password, token or code is written to logs or the audit log.
- Runtime guardrails are described in [docs/design.md](docs/design.md), section "Guardrails and security", and the threat model in [docs/threat-model.md](docs/threat-model.md).

## Accounts and access

- Built in Phase 13 (in review): local accounts with `viewer` and `admin` roles, TOTP MFA required for admins by default, server-side sessions, API tokens with an expiry of at most 90 days, and an audit log nobody can edit. Every API route needs a session or a token.
- Built in Phase 14 (in review): directory (LDAP) sign-in over LDAPS or StartTLS only, trusting only the CA bundle an admin uploads, with the host name checked. Usernames are escaped per RFC 4515 and empty passwords are refused before any connection. Directory groups map to `viewer` or `admin`; no mapped group means no access. The service bind password is write-only and kept in the vault; it is never written to logs, the audit log or any response. Directory users cannot create API tokens. Local accounts never touch the directory, so local admins work while it is down.
- Built in Phase 15 (in review): secrets typed in the settings screens (the LLM key, the Splunk tokens) are write-only and go straight into the vault; the API shows only whether one is set. Changing the LLM base URL or the Splunk host needs the secret again. Admins can unlock an account and reset another user's MFA from the Users screen. A warning appears 2 minutes before the idle sign-out, and background refreshes do not keep a session alive. Admins see insecure settings on the Security health page.
- Built in Phase 16 (in review): every LLM provider key is write-only and kept in the vault. **Hosted models are off by default**: until masking lands (Phase 21), a run whose agents use a hosted provider is refused unless an admin allows hosted models under Settings → Data policies. Model calls are recorded with provider, model, tokens and cost, never the prompt or the reply; SDK clients never follow redirects, and a hosted provider needs https.
- Built in Phase 17 (in review): Splunk node tokens and CA bundles are write-only and kept in the vault, each in its own environment's scope (or its client's, on a shared environment); a token of one environment can't be read, selected or tested from another. Node connections verify TLS by default, never follow redirects, and refuse loopback, link-local, cloud metadata and other reserved addresses. Discovery adds only the nodes an admin ticks and stores its token only on the node it was entered for. Parsemaxxing never creates Splunk roles in production: it generates a script for the Splunk admin, with no secret in it. A run's data policy comes from its customer; a run without a customer is refused while any stored policy forbids hosted models.
- Built in Phase 17b (in review): every registered add-on version's package is kept in a write-once store and its SHA-256 is checked on every read; a changed package is refused as "integrity failed" and raises an audit alert. Versions, packages and masked regression sets are never deleted. Every download is audited. Reverting is possible only on the sandbox `lab` until the deployment pipeline (Phase 18).
- Built in Phase 17c (in review): uploaded `Splunk_SA_CIM` packages and Splunk spec bundles are read in memory under fixed archive rules (no links, traversal, oversized members or header bombs; only the data model, `app.conf`, `.spec` and version files are read; nothing is extracted or run), need an admin session and are kept write-once. Installing a CIM package on the sandbox needs the admin to confirm its full SHA-256, because the package runs as an app there. XML in logs is parsed only through `defusedxml`, and XML with a DTD or entities is refused at upload.
- There are no default credentials. The first admin is created with a one-time setup token (`make setup-token`).
- Lost access: `parsemaxxing admin reset <user>` on the host (needs the database owner credentials) sets a new password, clears MFA, unlocks the account and revokes its sessions and tokens.
- Lost access for a directory user is fixed in the directory; `parsemaxxing admin reset` resets local accounts only.
- Do not expose the platform beyond localhost until Phases 12 to 14 are reviewed and merged. `make up` refuses a non-loopback `HTTPS_BIND` unless you set `PMX_ALLOW_UNAUTHENTICATED_NETWORK=yes`.

## Real log retention

Planned (Phase 21, design 7.19); today the platform deletes nothing on a schedule, so use synthetic logs or remove real samples yourself. Each customer's retention value (0 to 30 days) is stored since Phase 17 and enforced from Phase 21.

- **Deleted:** real samples (uploaded or pulled from Splunk), their copies in the sandbox's `pmx_` test index, raw lines in evidence, approval reports, drift bundles and console transcripts, and masking maps. They go 30 days after the job ends by default; an admin can shorten this per client down to 0 days. No setting allows more than 30 days.
- **Kept:** job metadata, ledger events, check results and numbers, add-on versions and packages, fix memory (configs and check messages only), and each version's masked regression set. Built since Phase 17b: a masked regression set is kept only if a secret scan is clean, no original token survives masking, the checks still pass on it and the approver saw it; no masking map is stored.
- **Not log data:** CIM library packages, their data models and spec keys hold no log lines and are kept for good. Since Phase 17c the field values behind a data model selection stay in the run record and will be deleted with it once the purge job lands (Phase 21); the ledger records only models, fit scores and counts.
- **Backups:** do not keep backups longer than 30 days, for the same reason. `make backup` deletes its own backups (the database and the add-on store files) older than 30 days; copies elsewhere are yours to delete.

## Licence

Parsemaxxing is source-available, not open source. Versions up to and including v1.0.0 (released as Parsewright) are under the MIT License and stay that way. Everything after v1.0.0, including v2, is under the [PolyForm Shield License 1.0.0](LICENSE): you may use, change and run it for any purpose, including inside your company or as an MSSP serving your own clients, but not to offer a product or service that competes with it, paid or free. Add-ons it generates for you are yours. The name and logo are covered by [TRADEMARKS.md](TRADEMARKS.md), and third-party components keep their own licences ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).
