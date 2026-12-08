# Setup

Every step from an empty machine to an approved add-on, then configuration, usage, tests and troubleshooting. Steps 1 to 7 were tested on a fresh Ubuntu 26.04 VM with v1; the Phase 12 additions (Docker secrets, the KEK, settings import, backups, the `https` profile) the Phase 13 additions (the first admin, sign-in, MFA, API tokens) the Phase 14 LDAP sign-in, the Phase 15 setup wizard and settings screens and the Phase 16 LLM providers and data policy are described from the code and its tests. The commands are for Ubuntu; on other systems, install the same tools your usual way.

The command line gets the stack running (Steps 1 to 5 and the setup token). After you create the first admin and enrol MFA, the web UI's setup wizard takes over: LLM provider, sandbox Splunk and the KEK backup ([Finish setup in the wizard](#finish-setup-in-the-wizard)).

**Contents**

- [What you need](#what-you-need)
- [Step 1: Install the tools](#step-1-install-the-tools)
- [Step 2: Let your user run Docker](#step-2-let-your-user-run-docker)
- [Step 3: Get the code and create `.env`](#step-3-get-the-code-and-create-env)
- [Step 4: Add the Splunk CIM add-on](#step-4-add-the-splunk-cim-add-on)
- [Step 5: Start everything](#step-5-start-everything)
- [Back up the KEK](#back-up-the-kek)
- [Create the first admin](#create-the-first-admin)
- [Finish setup in the wizard](#finish-setup-in-the-wizard)
- [Where settings live](#where-settings-live)
- [LLM providers and the data policy](#llm-providers-and-the-data-policy)
- [API token for the CLI](#api-token-for-the-cli)
- [Step 6: Start the first run](#step-6-start-the-first-run)
- [Step 7: Review and approve](#step-7-review-and-approve)
- [Messages that are safe to ignore](#messages-that-are-safe-to-ignore)
- [Upgrading from Parsewright (v1.0.0)](#upgrading-from-parsewright-v100)
- [Licence](#licence)
- [Real log retention](#real-log-retention)
- [Stop, restart or reset](#stop-restart-or-reset)
- [Configuration](#configuration)
- [Settings and secrets](#settings-and-secrets)
- [Backups](#backups)
- [HTTPS](#https)
- [LDAP](#ldap)
- [Usage](#usage)
- [Running tests and security checks](#running-tests-and-security-checks)
- [Project structure](#project-structure)
- [Troubleshooting](#troubleshooting)

## What you need

| Item | Requirement |
| --- | --- |
| Operating system | Linux or macOS. On Windows, use WSL2 |
| CPU | x86-64, 4 cores recommended. The Splunk image is x86-64, so on Apple Silicon it runs under emulation and is slower |
| Memory | At least 8 GB of RAM free for Docker (4 GB is the bare minimum) |
| Disk | At least 40 GB free, for the images, Splunk's data and the builds. Splunk pauses indexing when free disk drops below 5 GB |
| Tools | Docker Engine 26+, Docker Compose v2.23.1+ (volume subpath mounts for spec collection), `git`, `make`, `curl`, Python 3.10+ ([Step 1](#step-1-install-the-tools)) |
| Meta Model API key | From your Meta developer account. One run uses about 50k tokens |
| Splunkbase account | Free, to download the CIM add-on ([Step 4](#step-4-add-the-splunk-cim-add-on)) and the packages for the [CIM library](#cim-library-and-spec-bundles) |
| Internet access | To download the images and to reach the Meta Model API |

For development you also need Python 3.12+ and Node 24, plus [gitleaks](https://github.com/gitleaks/gitleaks) and [semgrep](https://semgrep.dev/) for `make security`.

If you added disk to a VM, check that the system can use it: `df -h /` should show the new size.

## Step 1: Install the tools

Skip this step if `docker --version` and `docker compose version` already show the versions above.

```bash
sudo apt update
sudo apt install -y git make python3 curl
curl -fsSL https://get.docker.com | sudo sh
```

For other systems, see [Install Docker Engine](https://docs.docker.com/engine/install/); on macOS or Windows, Docker Desktop includes Compose.

Check the versions:

```bash
docker --version          # 26 or later
docker compose version    # v2.23.1 or later
python3 --version         # 3.10 or later
```

## Step 2: Let your user run Docker

Run this once, then **log out and back in** so the change applies:

```bash
sudo usermod -aG docker $USER
```

Check it with `docker ps`, which must work without `sudo`.

**Why this matters:** the app itself doesn't depend on this group, but every `make` command that calls Docker does. Without it, `make up` stops with `permission denied while trying to connect to the docker API`.

If you can't change the group, use this form of the command in Step 5, which runs only Docker through `sudo`:

```bash
DOCKER="sudo docker" make up
```

`make down` and `make logs` always use plain `docker`, so in that case run `sudo docker compose down` and `sudo docker compose logs -f` instead.

> [!WARNING]
> Never run `sudo make up`. It stops with a message, because running the setup as root would leave `.env` owned by root, and your own commands would then fail with `open .env: permission denied`.

Members of the `docker` group have root-level access to the machine, so add only users you trust.

## Step 3: Get the code and create `.env`

```bash
git clone https://github.com/MKhalafHammad/Parsemaxxing.git
cd Parsemaxxing
make env
```

`make env` creates `.env` and generates every password. **It then ends with an error, and that is expected at this point:**

```text
created .env from .env.example
generated: SPLUNK_PASSWORD, POSTGRES_PASSWORD, POSTGRES_APP_PASSWORD
LLM_API_KEY is still a placeholder: set your Meta Model API key in .env
make: *** [Makefile:18: env] Error 2
```

`.env` was created correctly. The message is only a reminder to add your key, so open `.env` and set it:

```bash
nano .env        # set LLM_API_KEY=<your key>, then save
```

Nothing else needs a value: the passwords are generated, and the Splunk tokens are created in Step 5. Never commit `.env`.

`.env` holds bootstrap values: what the stack needs before the engine can read its settings store (the PostgreSQL connection, ports, the Splunk container's licence lines and admin password). The v1 runtime keys (`LLM_*`, `SPLUNK_HOST`, `PARSEMAXXING_TEST_INDEX` and the limits) still work there as read-only overrides, and so do the secrets (`LLM_API_KEY`, `SPLUNK_SEARCH_TOKEN`, `SPLUNK_DEPLOY_TOKEN`): set and not empty, they win over the vault ([Settings and secrets](#settings-and-secrets)). [.env.example](../.env.example) explains each line.

## Step 4: Add the Splunk CIM add-on

The CIM stage checks events against Splunk's Common Information Model data models, so Splunk needs this add-on. It is free, but Splunk licenses it, so it can't be included in this repository.

1. Sign in to Splunkbase with a free account and download [Splunk Common Information Model (CIM)](https://splunkbase.splunk.com/app/1621). Parsemaxxing's checks are pinned to version **8.7.0**.
2. Copy the `.tgz` into `lab/`, keeping its name:
   ```bash
   cp ~/splunk-common-information-model-cim_870.tgz lab/
   chmod 644 lab/*.tgz
   ```
   If you downloaded it on another computer, copy it to the server first:
   ```bash
   scp splunk-common-information-model-cim_870.tgz <user>@<server>:~/Parsemaxxing/lab/
   ```
3. Check that `ls lab/*.tgz` shows exactly one file. It must be a regular file, not a link.

This copy is what `make up` installs on the sandbox. To use every data model of that version in CIM checks, also upload the same package in **Environments → CIM library** after setup ([CIM library and spec bundles](#cim-library-and-spec-bundles)); until you do, runs use a small bundled test catalog of three models and say so.

> [!WARNING]
> **If you skip this step, setup stops partway.** `make up` starts Splunk and PostgreSQL, then fails at "preparing Splunk" with:
>
> `FAILED: the CIM add-on is not installed; put exactly one CIM package (a regular file, not a link) in lab/`
>
> The engine and the web UI don't start, and no Splunk tokens are created. To recover, add the file and run `make up` again. You don't need to wipe anything. The same message appears if `lab/` holds two packages.

## Step 5: Start everything

```bash
make up
```

This takes about 15 minutes the first time, mostly Splunk's first start. Always use `make up` rather than `docker compose up`, because it also prepares Splunk:

1. It creates `.env` if missing, and the Docker secrets in `secrets/` if missing: the KEK (`secrets/pmx_kek`) and the two database passwords, each owned by uid 10001 with mode 0400, and `secrets/pmx_proxy_hop` (the `https` proxy's header secret), owned by uid 1000 (the web container's user) with mode 0400. `make secrets` does the same on its own. It never overwrites one.
1. It starts Splunk and PostgreSQL and waits until they are healthy.
2. It creates the `pmx_test` index and three least-privilege service accounts (search, deploy, drift).
3. It installs the CIM add-on, restarts Splunk, and points the add-on's index macros at `pmx_*`.
4. It creates one fresh token per account and writes them to `.env` without printing them.
5. It builds and starts the engine and the web UI.

Success ends with:

```text
Parsemaxxing is up.
  UI:          http://localhost:3000
  Splunk Web:  http://localhost:8000  (user admin, password SPLUNK_PASSWORD in .env)
First run:     make first-run
```

While no admin account exists, it also prints:

```text
Setup needed: no admin account exists yet.
  1. make setup-token   (prints a one-time token, valid 60 minutes)
  2. open http://localhost:3000 and create the first admin with that token
```

Do that now: [Create the first admin](#create-the-first-admin). `make up` is safe to run again at any point, and it continues from where it stopped.

## Back up the KEK

**`secrets/pmx_kek` is the key-encryption key (KEK) of the vault. Losing it loses every secret stored in the vault (the LLM key and the Splunk tokens): nothing can decrypt them again. Back it up now, to somewhere off this server.**

**The file is owned by uid 10001 (the containers' user) with mode 0400, so your own user cannot read it. Print it with `sudo cat secrets/pmx_kek` and store the one line in a password manager or an offline place away from the server. Never put it in `.env`, the repository or a backup of the database.**

A backup of the database without the KEK cannot open the secrets in it, and the KEK without a database backup holds nothing; keep them apart.

Rotating the KEK (the engine must be stopped, and the new KEK must be written on the host):

```bash
docker compose stop engine
docker compose --profile cli up -d postgres-cli          # PostgreSQL on 127.0.0.1 for the host CLI
sudo sh -c 'umask 077; openssl rand -base64 32 > secrets/pmx_kek.new'
sudo PARSEMAXXING_KEK_FILE=secrets/pmx_kek .venv/bin/parsemaxxing secrets rotate-kek --new-kek-file secrets/pmx_kek.new
sudo mv secrets/pmx_kek secrets/pmx_kek.old && sudo mv secrets/pmx_kek.new secrets/pmx_kek
make secrets && make up                                   # hands the new file to uid 10001, mode 0400
```

`rotate-kek` rewraps every data key in one transaction; a running engine keeps the old KEK and is refused afterwards. Back up the new KEK as above. Keep `secrets/pmx_kek.old` until the engine starts cleanly, then delete it (`sudo shred -u secrets/pmx_kek.old`).

A first engine start against an empty vault adopts whatever KEK it is given, so if you restore a database onto a new server, put the matching KEK in `secrets/pmx_kek` before the first `make up` there.

## Create the first admin

There are no default accounts. The first admin is created with a one-time setup token.

1. Run `make setup-token`. It prints a new token, valid for 60 minutes and usable once. Every run of it replaces the previous token. The engine also keeps the token in `/app/.runs/setup-token` inside its container (mode 0600) and logs only that path.
2. Open http://localhost:3000. With no admin yet, the UI opens the setup page.
3. Paste the token, choose a user name and a password (12 to 128 characters; common passwords are refused), and create the admin.
4. Enrol MFA: add the key shown on the page to an authenticator app (there is no QR code yet; type the key, or use Copy), then enter the 6-digit code. Admins must use MFA by default.
5. **Save the 10 recovery codes now, somewhere off this server (a password manager).** Each works once, in place of an authenticator code. They are shown only once.

Use Chromium, Chrome, Edge or Firefox on this machine. They treat `http://localhost` as a secure context, so the `__Host-pmx_session` cookie works over plain http. Safari does not keep it; use the [`https` profile](#https) with Safari.

Other users: an admin adds them under **Users** (`/settings/users`) with a temporary password. Each user manages their own password, MFA, recovery codes and sessions under **Account security** (`/me/security`). The **Audit log** (`/settings/audit-log`) lists every sign-in, failure, lockout, MFA, user, role and token change, approval, rollback and kill-switch use, with the client IP; admins and viewers can read it, nobody can edit it.

**Lost access** (forgotten password, or lost authenticator and recovery codes): someone with the database owner credentials (`POSTGRES_PASSWORD` in `.env`) runs the break-glass reset on the host, with the `cli` profile up:

```bash
docker compose --profile cli up -d postgres-cli
.venv/bin/parsemaxxing admin reset <user name>
```

It asks for a new password twice without echo, clears MFA (the user enrols again at the next sign-in), enables and unlocks the account, revokes all of its sessions and API tokens, and writes an audit row.

While another admin can still sign in, they can do part of this from **Users** (`/settings/users`): **Unlock…** clears a lockout, and **Reset MFA…** removes a user's MFA (not your own) and ends their sessions; their API tokens keep working. Both ask for confirmation and are audited.

## Finish setup in the wizard

After MFA enrolment the UI opens the setup wizard (`/setup/continue`). The steps already done (setup token, first admin, MFA) show as Done. Your progress is saved; if you leave, Overview shows a setup checklist with **Continue setup**, and the wizard resumes at the first open step.

| Step | What you do | Needed to finish |
| --- | --- | --- |
| LLM provider | Base URL, model and API key, **Save**, then **Test** (one tiny completion, 15 s at most) | Yes (you can **Skip for now** and come back) |
| Sandbox Splunk | Host, port, the search token and the deploy token, **Save**, then **Test** (each token, the Splunk version, whether the CIM add-on is installed) | Yes |
| KEK backup | Copy the KEK off the server as in [Back up the KEK](#back-up-the-kek), then tick the box. The wizard never asks for the key itself | Yes |
| Production environment | **Add one now** opens the add-environment wizard ([Add a production environment](#add-a-production-environment)), or **Later** | No |

With the bundled stack, `make up` passes the LLM settings and the Splunk tokens from `.env`, so those fields show **Managed by environment variable** and are read-only; only **Test** is needed there. A Test counts on the checklist only while the settings it tested are unchanged.

**The KEK step: print the key with `sudo cat secrets/pmx_kek`, store it in a password manager or an offline place, then clear the terminal and its scrollback (for example `clear && printf '\033[3J'`). Never paste the KEK into Parsemaxxing, a chat or a ticket.** The acknowledgement is tied to the KEK in use: after `rotate-kek` the checklist asks again.

API keys and tokens you type are write-only: after **Save** they go into the vault and the page shows only "Set" and when it was last changed.

## Where settings live

| Page | Holds | Who changes it |
| --- | --- | --- |
| Settings > General | Every settings group from the engine (run limits, ingest caps, backup recipient, sign-in and session times, the default theme), each with its source: default, set here, or managed by an environment variable (read-only, with the variable's name) | Admins; the sign-in group also asks for your password |
| Settings > LLM providers and agents | Providers (add from a preset, edit, Test, Remove), the model each agent uses (primary and fallback), the kill switch, and the default provider form (base URL, model, API key, Test) used while no provider is registered ([LLM providers and the data policy](#llm-providers-and-the-data-policy)) | Admins (viewers read) |
| Settings > Budgets | Tokens and cost today, the per-run token and cost caps, the daily token budget and daily cost cap, calls at once | Admins (viewers read) |
| Settings > Data policies | Whether hosted models may receive samples, platform default; each production environment overrides it on its **Data policy** tab | Admins (viewers read) |
| Environments | Customers, sandboxes and production environments, their nodes, tokens, clients and indexes ([Add a production environment](#add-a-production-environment)); **CIM library** and **Spec bundles** ([CIM library and spec bundles](#cim-library-and-spec-bundles)) | Admins (viewers read) |
| Settings > Sandbox Splunk | Host, port, search and deploy tokens, Test; an environment setting for `lab`, not a platform one | Admins |
| Settings > Authentication | LDAP ([LDAP](#ldap)) | Admins |
| Settings > Users, API tokens, Audit log | Accounts, tokens, the audit trail | Admins (viewers read the audit log) |
| Settings > Security health | Checks: KEK file and vault, MFA for admins, local break-glass admins, ledger and audit chains, backup age, TLS, expiring tokens, placeholder values, debug logging; **Verify integrity now** | Admins only (viewers cannot open it) |
| Settings > Settings history | Every change, newest first; secret changes show as "value not shown" | Read by everyone; viewers do not see sign-in, LDAP or vault rows |
| Settings > About | Version, commit, applied migrations, licence, supported Splunk versions | Read by everyone |

Each section is saved on its own. If someone else saved the same section after you opened it, Save is refused and offers **Reload**. Viewers see every value with Save shown as "Admin only".

**Export and import** (Settings > General): export downloads the non-secret settings as JSON. Import first shows every change as a row and applies nothing until **Apply changes**; the apply is refused if the settings changed since you reviewed them. Secrets, the LLM base URL and the Splunk host and port are never changed by an import.

**Theme.** Choose light, dark, system or the platform default in the user menu (top right). The choice is a cookie in your browser only; the platform default is `ui.default_theme` on General.

**Idle sign-out.** After 30 minutes without activity (`auth.idle_timeout_minutes`) you are signed out. Two minutes before, a banner says so with **Stay signed in**. Background refreshes do not count as activity, so an open tab still times out. The 12-hour absolute limit cannot be extended.

## LLM providers and the data policy

**Hosted models are off by default.** `data_policy.hosted_models_allowed` is false until masking at the LLM client lands (Phase 21), so no sample goes to a hosted provider unless an admin allows it. With this default, a run whose agents use a hosted provider is refused at upload with a message that names the agent, the provider and the scope, and the Overview checklist shows **Allow hosted models, or assign on-prem models**. The provider built from `LLM_BASE_URL` (the bundled Meta Model API default) counts as hosted.

Pick one before the first run:

| Choice | Do this | When |
| --- | --- | --- |
| Allow hosted models | **Settings → Data policies**, **Allow hosted models**, confirm (the engine route is `PUT /settings/data_policy`, admin session only, so not from the CLI with an API token) | Only synthetic logs (the bundled fixtures). Real logs must not reach a hosted model before Phase 21 |
| Use an on-prem model | **Settings → LLM providers and agents**, **Add provider**, a self-hosted preset (vLLM, Ollama, LM Studio) or your own URL, hosting **On-prem**, then **Test** and assign it to every agent | Any log, as long as the model really runs inside your network |

**Which policy a run follows.** Pick its customer in **New run** (optional). A run with a customer may use hosted models only if the platform, its sandbox and every environment that customer is in allow them (and, on a shared environment, that customer's own row). A run without a customer is refused while any stored policy anywhere forbids hosted models, so pick the customer when one environment forbids them and another allows them.

**Providers.** **Add provider** fills the form from a preset (Meta Model API, OpenAI, Azure OpenAI, Anthropic, Google Gemini through its OpenAI-compatible endpoint, Mistral, vLLM, Ollama, LM Studio); you set the model, the API key and the prices. The key is write-only: it goes into the vault, and the page shows only "Set". Changing the base URL needs the key again. A hosted provider needs an `https://` URL; the engine never follows a redirect to another host. **Hosted** or **On-prem** is what you declare: mark a provider on-prem only if it runs inside your network.

**Test** makes one tiny call per structured-output mode (strict JSON schema, then a tool call, then JSON mode with validation) and records the first one that works. A provider must pass Test before an agent can use it, and changing its URL, kind or model clears the result. Test calls count against the day's budget.

**Agents.** Each agent (Profiler, Index-time, Extraction, CIM mapper; Router and Drift Analyst later) gets a primary and an optional fallback. The fallback is used only when the primary fails at the network or service level (connection, timeout, 408, 409, 429, 5xx), never to retry a bad answer, and never if the data policy forbids it.

**Budgets.** Settings → Budgets: a per-run token cap and cost cap, a daily token budget and a daily cost cap, all across every provider. Costs come from the prices you enter, which start at 0: a provider left at 0 is never stopped by a cost cap (the page warns). The run cost cap is checked before each call, so the last call of a run can go over it. **Stop all model calls…** on LLM providers and agents is the kill switch; a banner on every page shows it is on.

**The v1 settings.** While no provider is registered, the `llm` settings (or `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`) are the one provider `default` for every agent, and it is treated as hosted. With an `http://` URL there no run can start: register that server as an on-prem provider instead.

## Add a production environment

Built in Phase 17 (in review). Production environments are registered, discovered and tested; nothing is deployed to them yet (Phase 18), and every run is still built and tested on the sandbox `lab`. Only `lab` runs jobs: other sandboxes can be added and tested, but a run on them is refused until a later phase.

**Before you start**

1. Add the customer: **Environments → Customers → Add customer** (an id such as `globex`, a name, and real-sample retention in days, 0 to 30, default 30; deletion is enforced from Phase 21). A shared (MSSP) environment needs its customers first too.
2. Create the service accounts on the Splunk side (next section) and keep the read token at hand.

**The wizard** (**Environments → Add environment**):

| Step | What you enter |
| --- | --- |
| Type and customer | Name and id, kind (production or sandbox), model (dedicated to one customer, or shared by several), the customer, the sandbox it is tested on |
| How Parsemaxxing connects | **Connected** (Parsemaxxing reaches each node on port 8089) or **Handoff only** (no network path), and delivery mode (`handoff` by default). These can't be changed after you create the environment yet |
| Entry search head and nodes | Connected: the search head (or standalone) management URL, `https://<host>:8089`, and the read token. **Discover** lists the nodes Splunk reports; tick the ones to add. Nothing unticked is added. The token is stored only on the node you entered; add each other node's token on **Credentials**. Hosts marked **Reported by the node, not verified** come from a deployment server's client list: check them before ticking. Handoff-only: enter the nodes, roles and versions by hand |
| Clients and indexes | Shared only: the index pattern with `<client>` (for example `cus_<client>_*`) and each client's exceptions. Overlaps between clients, and shared indexes such as `main`, `summary` or `notable`, are refused |
| Run all tests | Each node's test (120 s for all nodes at most) |

You can also start from an existing environment (**New environment from this one**): its non-secret settings are copied; nodes, tokens and CA bundles never are.

**Connection test.** **Test** on a node (Connection tab) or **Run all tests** checks, in order: DNS, TCP, TLS, the token, the role's capabilities, the Splunk version, the node's roles and the token's expiry. Each step shows what failed and how to fix it. TLS is verified by default; upload the node's CA bundle in its node dialog. Turning verification off is per node, admin-only, audited and shown as a warning wherever the node appears. Management URLs must be `https`, and loopback, link-local, cloud metadata and other reserved addresses are refused. Tests run when you press the button; there is no schedule.

**Token expiry.** The expiry is read from each token. The environment shows a warning 14 days before and once a token has expired. Replace it on **Credentials**.

### Service accounts

Parsemaxxing never creates roles in production. **Credentials → Show the Splunk role script** shows a bash script that a Splunk admin reads and runs on a node of that environment:

- `parsemaxxing_read`: searches only the indexes you list and `_internal`, with no write capability. On a dedicated environment, enter the indexes under **Indexes this account may search**; on a shared one the script uses every client's allowlist. With no indexes the read role can search only `_internal` (the page warns).
- `parsemaxxing_deploy` (tick **Include parsemaxxing_deploy**, managed delivery only): installs apps, searches no index. Its capabilities are not final until the lab probe answers them (lab question Q12).
- Each account gets a token valid for 90 days. The script asks for the admin password and each new password when it runs and passes them to `curl` on standard input; it holds no secret. It verifies TLS against `CA_FILE` (default `$SPLUNK_HOME/etc/auth/cacert.pem`), with `SPLUNK_URL` set to a host name the node's certificate names.
- Paste each printed token into **Credentials** for its node. Tokens are write-only: the page shows only whether one is set, when, and the days left.

Until lab question Q16 is answered, the read role also has `list_all_objects` and `rest_properties_get` and keeps `_internal` (accepted risk R34 in the threat model).

### Supported versions

From `engine/parsemaxxing/environments/versions.py`:

| Splunk Enterprise | Supported | Minimum Splunk_SA_CIM |
| --- | --- | --- |
| Below 10.2 | No: the test fails with "Splunk Enterprise <version> is not supported; Parsemaxxing supports 10.2 and later" | — |
| 10.2, 10.4, 10.6 (tested) | Yes | 6.3.0 |
| 10.7 and later | Yes | 8.5.0 |

Below the CIM minimum the environment shows the problem and names the minimum. A production environment whose Splunk major and minor version differ from its sandbox's shows a warning; on its **Sandbox** tab you can mark the mismatch as blocking instead.

### Handoff-only environments

For production with no network path from Parsemaxxing (offline or air-gapped). Choose **Handoff only** in step 2. No node is tested and nothing connects to the network; you enter each node's roles and the Splunk and CIM versions by hand. Its health shows **No connection (handoff only)**. Delivery to it is a handoff bundle (Phase 18).

## CIM library and spec bundles

Built in Phase 17c (in review). Both are uploaded once per version, kept for good in this install, and never shipped, fetched or shared by Parsemaxxing. Every upload and change needs an admin session (an API token or the CLI cannot do it) and is in the audit log.

### CIM library

CIM checks use the data model definitions of the `Splunk_SA_CIM` version each environment runs, exactly x.y.z.

1. Download `Splunk_SA_CIM` from Splunkbase under your team's account, for every version your environments run. Note the SHA-256 checksum Splunkbase shows.
2. **Environments → CIM library → Upload Splunk_SA_CIM…**: choose the `.tgz` or `.spl` (64 MB at most). Paste Splunkbase's SHA-256 if you have it: a different file is refused with `checksum_mismatch` before it is read.
3. Accepted: 6.3.0 or later and below 9.0.0, with the app folder `Splunk_SA_CIM`. Nothing in the package is run or extracted: only `default/app.conf` and the data model files are read. A version already in the library is never replaced; the same file again changes nothing.

On each environment's **CIM and versions** tab:

- **Refresh** reads the installed version and every data model with the read account. Handoff-only environments take the version you enter.
- **Matches the library** or **CIM work blocked** with the message "Upload Splunk_SA_CIM <version>, the version installed in <environment>". A block stops only the CIM stage; the parsing stages still run.
- **Local changes to data models**: per model same, modified (with the difference), only in the environment, only in the package, or unknown when the definition could not be read (never shown as same; lab question Q21 is open). If a model was changed, choose whether runs use the package definitions or the modified ones.
- **Install CIM on lab…** installs a library version on the sandbox. Compare the full SHA-256 in the dialog with Splunkbase's checksum, then tick the box: the package runs as an app on the sandbox, so the hash is what you approve. It is refused while a run is active on `lab`. Each install is in the audit log and the ledger. Runs re-read the sandbox's CIM version at start; if it changed, the CIM stage is blocked until you refresh.

**Settings** (group `cim`, Settings → General; platform or per environment):

| Setting | Default | Does |
| --- | --- | --- |
| `cim.min_fit` | 0.5 | A data model the fit score ranks below this is refused, unless the CIM mapper says the score could not see the fields it relies on; the approval report then flags it |
| `cim.library_required` | false | **false:** with no library package for the sandbox's CIM version, runs use the bundled test catalog (Authentication, Network_Traffic, Web) and warn. **true:** they block the CIM stage with the message above. Set it to true once your sandbox's version is in the library |

### Spec bundles

The gate checks every Splunk setting it writes against the `.spec` files of the sandbox's Splunk version: an unknown setting is blocked, a deprecated one is a warning. Without a bundle for that version the check is skipped, and the run and the approval report say "key check skipped".

- **From the sandbox:** **Environments → Spec bundles → Collect from lab**. With Docker, the engine reads the sandbox's `etc/system/README`, `etc/system/default` and `etc/splunk.version` through read-only mounts of only those paths (`/opt/splunk-specs`, `PARSEMAXXING_SPLUNK_SPECS_DIR`); the rest of Splunk's `etc` (its `splunk.secret`, `passwd` and credentials) never reaches the engine. These mounts need Docker Engine 26+ and Compose 2.23.1+. Outside Docker, set `PARSEMAXXING_SPLUNK_SPECS_DIR` to a folder with the same three paths, or upload instead.
- **For another version:** on any node that runs it:
  ```bash
  tar czf specs.tgz -C $SPLUNK_HOME/etc system/README system/default/props.conf splunk.version
  ```
  then **Upload spec bundle…** (64 MB at most). Only the `.spec` files, `system/default/props.conf` and `splunk.version` are read. Uploaded from a Missing row, a bundle for a different version is refused unless you confirm it.
- Bundles are never replaced or deleted. Never commit these files: they are part of Splunk's licensed software.

### Log formats

Uploads accept `.log`, `.txt`, `.json`, `.csv`, `.tsv` and `.xml` (and `.gz` of one file), in UTF-8, UTF-16 with a byte order mark, or Latin-1; the bytes are kept as uploaded. XML that declares a DTD or entities is refused. Code detects the format first; if the Profiler disagrees, the run waits in profile review for you to pick the format, even when the run skips review. The matrix is in [formats.md](formats.md).

## API token for the CLI

`run`, `update`, `approve`, `reject`, `promote`, `rollback` and `kill` go through the engine API with an API token, so they get the same role checks and audit rows as the UI. `run`, `update` and `promote` also need the engine running (`make up`, or `parsemaxxing serve` and `parsemaxxing worker`). `run --local` uses neither the API nor PostgreSQL.

1. In the UI, open **API tokens** (`/settings/api-tokens`) and create a token: a name (for example `cli`), the role `admin` (these commands need it), and an expiry of 1 to 90 days.
2. Copy the `pmxt_...` value. It is shown once.
3. Give it to the CLI in one of two ways. Never put it on the command line or in `.env`:
   - a file only you can read: `install -m 600 /dev/null ~/.pmx-token`, paste the token into it with an editor, then pass `--token-file ~/.pmx-token` (the file must be mode 0600 or 0400 and not a link);
   - or `export PARSEMAXXING_API_TOKEN=<your token>` in your shell.

The CLI talks to `PARSEMAXXING_API_URL` (default `http://127.0.0.1:8080`). Plain http is allowed only for `localhost`, `127.0.0.1`, `::1` or `engine`; any other host needs https. A token stops working when it expires, when it is revoked, and when its owner's password or role changes or the owner is disabled or reset. A token never has a higher role than its owner has now.

`make first-run` and the `demo/` scripts send the token from `PARSEMAXXING_API_TOKEN`: `export PARSEMAXXING_API_TOKEN=$(cat ~/.pmx-token)` first.

## Step 6: Start the first run

Sample logs come with the repository, in `engine/parsemaxxing/generator/fixtures/`. All of them are synthetic, with 300 events each:

| File | Format |
| --- | --- |
| `acme_vpn.json` | JSON (a good first run) |
| `acme_fw.log` | key=value |
| `acme_ssh.log` | syslog |
| `acme_proxy.csv` | CSV |

Ignore the `.manifest.json` files: they are answer keys, and you don't need to upload them.

1. Allow hosted models for these synthetic logs, or assign an on-prem provider ([LLM providers and the data policy](#llm-providers-and-the-data-policy)). Without one of them the run is refused with "This run cannot start: …".
2. Open http://localhost:3000 and click **New run**.
3. Choose `engine/parsemaxxing/generator/fixtures/acme_vpn.json` as the log file, then click **Start run**. Vendor, product and timezone are optional.
4. Check what the Profiler found on the profile review screen, then click **Confirm profile**.
5. Watch the agents work. Each attempt is deployed to Splunk and checked. The run takes a few minutes and stops at **Awaiting approval**.

**Or from the terminal:** `.venv/bin/parsemaxxing run engine/parsemaxxing/generator/fixtures/acme_vpn.json --token-file ~/.pmx-token` ([API token for the CLI](#api-token-for-the-cli)). `make first-run` uses the same token from `PARSEMAXXING_API_TOKEN` and needs the same data-policy step; when the engine refuses the run it prints the engine's reason. Uploading the same log twice opens the existing run.

## Step 7: Review and approve

A human approves every add-on before it is promoted, so this last step is yours. Approve, reject and New run need the `admin` role; viewers see them disabled with "Admin only".

1. Open the run's page from Step 6, or start at http://localhost:3000.
2. Review raw vs parsed events and the configuration.
3. Click **Approve** and confirm.

The run ends as `done`, and the add-on appears in the TA registry.

Splunk Web is at http://localhost:8000 (user `admin`, password `SPLUNK_PASSWORD` from `.env`).

> [!IMPORTANT]
> **The web UI and Splunk Web open only on the machine running Parsemaxxing, not from another machine.** This is a security choice: sign-in, roles (Phase 13) and LDAP (Phase 14) are built but still in review, so every port is bound to `127.0.0.1`, and the UI accepts only `localhost:3000` and `127.0.0.1:3000` (plus the `https` profile's host name, [HTTPS](#https)). Use a browser on that same machine.

## Messages that are safe to ignore

| Message | When | Why it's fine |
| --- | --- | --- |
| `LLM_API_KEY is still a placeholder` and `make: *** [Makefile:18: env] Error 2` | `make env`, before you set the key | `.env` was created. Set the key ([Step 3](#step-3-get-the-code-and-create-env)) |
| `unhealthy` in `docker compose ps` | While Splunk starts or restarts | `make up` keeps waiting, and it clears once Splunk is ready. It's a problem only if it lasts more than 15 minutes |
| A failed attempt in a run | During a run | That is the fix loop: Splunk's evidence goes back to the agent, which tries again. Each stage gets up to 5 attempts |
| `(already known)` after the job id | `make first-run` again | The same log already has a run, so the script follows that run instead of starting another |

## Upgrading from Parsewright (v1.0.0)

1. Stop the old stack, keeping its data: `docker compose -p parsewright down` (never add `-v`).
2. In `.env`, rename every `PARSEWRIGHT_*` key to `PARSEMAXXING_*` and set `PARSEMAXXING_TEST_INDEX=pmx_test`. The engine refuses to start while an old key is set, and names the new one.
3. Run `make up`. It backs up the old `parsewright_*` volumes into `backups/`, copies them into the new `parsemaxxing_*` volumes, and leaves the old ones in place. The database migration renames the app role to `parsemaxxing_app`. The backup holds your v1 runs, so it can contain real log samples: delete `backups/v1-volumes-*` once the upgrade works, and within 30 days at most.
4. Add-ons you already built keep their `TA-parsewright-*` names and can still be updated and rolled back. On every start the one-shot `migrate` service also moves each registered version's package from the runs folder into the add-on package store and prints a report (stored, missing or mismatch per version). Check it with `docker compose logs migrate`, under **Add-ons** (admins), or run `parsemaxxing addons migrate-store` again on the host (exit code 5 when a package is missing or changed). A missing package is reported, never skipped silently. New add-ons are named `TA-parsemaxxing-*`. The old `pw_test` index is left alone; remove it by hand when you no longer need it.
5. `make up` also created `secrets/` with a new KEK: [back it up](#back-up-the-kek). Your v1 `.env` keeps working; to move its values into the settings store and its secrets into the vault, see [Settings and secrets](#settings-and-secrets).

## Licence

Parsemaxxing is source-available, not open source. Versions up to and including v1.0.0 (released as Parsewright) are under the MIT License and stay that way. Everything after v1.0.0, including v2, is under the [PolyForm Shield License 1.0.0](../LICENSE): you may use, change and run it for any purpose, including inside your company or as an MSSP serving your own clients, but not to offer a product or service that competes with it, paid or free. Add-ons it generates for you are yours. The name and logo are covered by [TRADEMARKS.md](../TRADEMARKS.md), and third-party components keep their own licences ([THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)).

## Real log retention

Planned (Phase 21, design 7.19). Today nothing is deleted on a schedule: use synthetic logs, or remove real samples and their jobs yourself. Each customer already has a retention value (0 to 30 days, default 30, on **Environments → Customers**); it is stored but not enforced until Phase 21.

When it lands: real samples (uploaded or pulled from Splunk), their copies in the `pmx_` test index, raw lines in evidence, reports and transcripts, and masking maps are deleted 30 days after the job ends by default. An admin can shorten this per client down to 0 days; nothing is kept longer than 30 days. Job metadata, ledger events, check results and numbers, add-on versions and each version's masked regression set stay.

Built since Phase 17b: the samples kept with an add-on version forever are a **masked regression set**, never the real lines. When a run passes, its samples are masked (IPs, host names, users, emails, MACs, secrets, URL values and long free text replaced by fake values, with a random key that is thrown away), the set is checked by a secret scan and by a second check that no original token is left, and the run's final checks are re-run on it in the sandbox. The approval report shows the masked lines; the set is kept only if you approve with it shown. Otherwise the version has no regression set and the report says why. Masked sets and add-on packages are never deleted.

Since Phase 17c: the field values behind a data model selection (value profiles, the field plan, unmapped values) are kept in the run record with the samples and will be deleted with it; the ledger holds only models, fit scores and counts. CIM library packages and spec bundles hold no log lines and are kept for good.

**Do not keep backups longer than 30 days**, so real logs in them age out too. `make backup` and `parsemaxxing backup` delete their own backups older than 30 days in the backup folder at each run (`make backup` its add-on store files too); copies you made elsewhere are yours to delete ([Backups](#backups)).

## Stop, restart or reset

```bash
make down                # stop the stack; all data is kept
make up                  # start it again
make logs                # follow the logs
docker compose down -v   # stop and DELETE all Splunk and PostgreSQL data
```

To start from nothing, run `docker compose down -v`, delete the folder, and go back to [Step 3](#step-3-get-the-code-and-create-env). Save your CIM `.tgz` first. Deleting the folder also deletes `secrets/`, including the KEK: the new stack gets a new one, and the old vault's secrets are gone with the old database.

**Without Docker, against your own Splunk** (the lab setup): follow [docs/lab-findings.md](lab-findings.md), "Lab setup", set `SPLUNK_HOST`, `SPLUNK_PORT` and the tokens in `.env`, then `make setup` and `.venv/bin/parsemaxxing serve`. `make setup` needs Docker running even here, because `make secrets` hands the secret files to uid 10001 through a throwaway container. An engine on the host cannot read that KEK, so point `PARSEMAXXING_KEK_FILE` at a KEK file your own user owns (mode 0400, made with `umask 077; openssl rand -base64 32 > <file>`), and back that file up as above.

## Configuration

Bootstrap values live in `.env`; runtime settings in the settings store and secrets in the vault ([Settings and secrets](#settings-and-secrets)). [.env.example](../.env.example) documents each variable: what it is, whether it is required and where to get it. Docker Compose reads `.env` and refuses to start if a required value is missing. The KEK and the database passwords the containers use are Docker secrets in `secrets/`, never in `.env`.

| Docker Compose profile | Turn on with | Adds |
| --- | --- | --- |
| `cli` | `docker compose --profile cli up -d`, or `COMPOSE_PROFILES=cli` in `.env` | PostgreSQL on `127.0.0.1:${POSTGRES_PORT}` (default 55432) for the CLI on the host. Without it PostgreSQL is not published at all |
| `https` | `COMPOSE_PROFILES=https` in `.env` | A Caddy reverse proxy with TLS and HSTS in front of the web UI ([HTTPS](#https)) |

Both together: `COMPOSE_PROFILES=cli,https`.

**Add-on package store.** Every registered add-on version's package lives in a write-once store, one `<sha256>.tgz` file per package. In Docker it is the named volume `ta-store` at `/var/lib/parsemaxxing/ta-store` (engine and `migrate` only). Outside Docker the engine uses `PARSEMAXXING_TA_STORE`, default `.ta-store/` in the repository (git-ignored). Never edit or delete files there: a changed file shows as "integrity failed" and blocks that version; recover it from a backup ([Backups](#backups)).

**Using a self-hosted Muse Spark Open (on-prem mode).** Run Muse Spark Open, or any model, behind an OpenAI-compatible endpoint inside your network (for example `https://llm.example.com/v1`). Register it under **Settings → LLM providers and agents → Add provider** with hosting **On-prem**, the model name your server exposes and its key (any placeholder if none), **Test** it and assign it to every agent ([LLM providers and the data policy](#llm-providers-and-the-data-policy)). Sample logs then never leave your network, and runs start with hosted models still forbidden. Pointing `LLM_BASE_URL` at it is not enough on its own: that provider counts as hosted, and with an `http://` URL there no run can start. Never put a key in a URL: a base URL with a user name or password (`https://user:pass@...`) is refused.

**Serving the UI on the network, outside Docker.** Start the UI with `HOSTNAME=0.0.0.0` (set it explicitly: shells often set `HOSTNAME` to the machine's name) and add the server's address to `ALLOWED_HOSTS` and `WEB_ORIGINS` (see the note at the end of [.env.example](../.env.example)), then open the port in the server's firewall. With firewalld, `sudo firewall-cmd --add-port=3000/tcp --permanent` changes only the saved rules: run `sudo firewall-cmd --reload` to apply them. Every route needs a sign-in, but exposure beyond localhost is not supported until Phases 12 to 14 are reviewed and merged, and over plain http on a host name other than `localhost` browsers drop the `__Host-` session cookie: use https there.

## Settings and secrets

The engine reads its runtime settings (LLM endpoint and model, Splunk host and port, test index, budgets, ingest caps, backup recipient) from the settings store in PostgreSQL, and its secrets (the LLM key, the Splunk search and deploy tokens) from the vault, encrypted with AES-256-GCM under the KEK. Settings are read when a process starts: a change applies after a restart (the Test buttons read the saved values at once). Admins change them in the web UI under **Settings** ([Where settings live](#where-settings-live)). An existing v1-style `.env` can be imported once from the command line:

```bash
docker compose --profile cli up -d postgres-cli     # PostgreSQL on 127.0.0.1 for the host CLI
sudo PARSEMAXXING_KEK_FILE=secrets/pmx_kek .venv/bin/parsemaxxing settings import-env --dry-run
sudo PARSEMAXXING_KEK_FILE=secrets/pmx_kek .venv/bin/parsemaxxing settings import-env
```

`sudo` is needed only to read the KEK (owned by uid 10001). The import shows a diff (secret values are never shown), is safe to run again (a value already stored is "unchanged"; a changed secret is replaced), and ends with the variables that can now be removed from `.env`. A variable that stays in `.env` and is passed to the engine overrides the stored setting and shows as "managed by environment".

**Which secret is used.** `LLM_API_KEY`, `SPLUNK_SEARCH_TOKEN` and `SPLUNK_DEPLOY_TOKEN` work like the other overrides: set and not empty in the engine's environment, the variable wins over the vault; empty or unset, the vault value is used. The Docker stack passes them from `.env`. Each `make up` deletes the old Splunk tokens in Splunk and writes new ones (valid 7 days) into `.env`, so the engine always gets the current ones; you do not need to run the import again after `make up`.

To keep the LLM key only in the vault, remove `LLM_API_KEY` from `.env` (or leave it empty) after the import; `make up` then warns and goes on, and runs fail if the vault has no key either. A value in `.env` sits in the engine container's environment, where `docker inspect` and `/proc` can show it.

Listing the removable `.env` keys in the web UI is **planned** (it needs an engine API). `SPLUNK_DRIFT_TOKEN` is no longer read by the engine; the drift pipeline (Phase 22) will use it.

**Ledger check.** Every ledger row is chained to the one before by SHA-256. With the `cli` profile up:

```bash
.venv/bin/parsemaxxing ledger head                              # prints <id>:<hash>; keep it off the server
.venv/bin/parsemaxxing ledger verify --expect-head <id>:<hash>   # exit code 5 means a problem
```

`verify` reports edited, removed or moved rows. A removed tail is detectable only against a head recorded earlier, so record the head now and then (every backup records it too). A database superuser who recomputes the whole chain after your last recorded head is not detected.

## Backups

Backups are encrypted with [age](https://age-encryption.org/) to a public key; the private key never lives on the server. Make the key pair on another machine:

```bash
age-keygen -o pmx-backup.key        # keep this file off the server; it prints the public key (age1...)
```

| Command | Backs up | Recipient (public key) from |
| --- | --- | --- |
| `make backup` | `pg_dump` of the database, piped into `age` in a container with no network, written to `backups/pmx-<UTC time>.dump.age` (folder 0700, file 0600), and the add-on package store, written to `backups/pmx-<UTC time>.store.tar.age` with its own `.sha256` file | `secrets/backup_recipients.txt` (yours to create and read), one `age1...` key per line, or the file named by `PMX_BACKUP_RECIPIENTS` |
| `parsemaxxing backup [--out-dir backups]` (engine CLI, with the `cli` profile up) | The same database dump, from the host. It does not include the add-on package store: use `make backup` | The setting `backup.age_recipient`, or `PARSEMAXXING_BACKUP_RECIPIENT` |

`make up` and `make secrets` change only their own four files in `secrets/` (`pmx_kek`, `postgres_password`, `postgres_app_password`, `pmx_proxy_hop`); `backup_recipients.txt` stays yours.

Each backup gets a `<backup>.sha256` file beside it (0600). Line 1 is in `sha256sum` format (the SHA-256 of the encrypted file and its name), line 2 is `ledger-head <id>:<hash>`, the newest ledger row at backup time. Keep the two together: a restore refuses a backup without its checksum file, or one that does not match it. Someone who can rewrite both files can change the recorded head too, so also keep a head off the server ([Ledger check](#settings-and-secrets)). The backup tools give `pg_dump`, `pg_restore` and `age` only a minimal environment (`PATH`, `HOME`, `LANG` and the `PG*` connection values), never the engine's other variables.

Restore (replaces every row in the database; stops the engine and the UI first; type `RESTORE` to confirm):

```bash
make restore FILE=backups/pmx-<UTC time>.dump.age IDENTITY=/path/to/pmx-backup.key
make up
```

Before it writes anything, `make backup` checks that every package the database refers to is in the store with its SHA-256; if one is missing or changed it stops, writes nothing and deletes no older backup. `make restore` restores the store file next to the dump first, when there is one: it adds each package through the store (an existing package is never overwritten), checks every package's hash, restores the database, and then checks that every package the database refers to is in the store. Any mismatch fails the restore. A backup made before Phase 17b has no store file, and the store is left as it is.

`make restore` prints the recorded head; after `make up`, check the restored ledger with `.venv/bin/parsemaxxing ledger verify --expect-head <id>:<hash>` (`cli` profile up). On a fresh database volume, run `docker compose run --rm migrate` first, so the app role exists. `make restore-test` runs the whole round trip in a separate compose project and leaves your stack alone; CI runs it on every pull request.

`parsemaxxing restore <file> --identity <key> --target-dsn <dsn> --yes` does the same for the database from the host CLI (not the add-on store) and then verifies the restored ledger against the recorded head.

`make up` and `make backup` also keep `backups/index/`: one empty file per backup, named like the backup, which the engine reads (read-only) to show the backup age in Security health. It holds no data. To keep backups elsewhere, set `PMX_BACKUP_DIR=/path` in `.env` (a value exported in your shell wins); `make up`, `make backup` and the engine's index mount all read it.

What a backup does not hold: the KEK ([back it up separately](#back-up-the-kek)). The add-on package store is the only copy of every released add-on version: keep `make backup` running, because a lost or changed store file can only be recovered from a backup. **Do not keep backups longer than 30 days**; both backup commands delete their own backups (and `.sha256` files) older than 30 days in the backup folder after each new one.

## HTTPS

The optional `https` profile puts Caddy in front of the web UI with TLS and HSTS (`max-age=31536000`). Set in `.env`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `COMPOSE_PROFILES` | unset | `https` turns the proxy on |
| `PMX_PUBLIC_HOST` | `localhost` | The host name the browser uses; the web UI accepts it with and without the port |
| `HTTPS_PORT` | `8443` | The published port |
| `HTTPS_BIND` | `127.0.0.1` | The host address it listens on. Sign-in (Phase 13) and LDAP (Phase 14) are built but still in review, so `make up` refuses any address other than loopback unless you also set `PMX_ALLOW_UNAUTHENTICATED_NETWORK=yes` in your shell to accept that risk |
| `PMX_TLS` | `internal` | `internal` (Caddy's own CA, kept in the `caddy-data` volume; browsers warn until you trust it) or `/certs/<cert>.pem /certs/<key>.pem` for your own certificate in `./certs` |

Then `make up` and open `https://<PMX_PUBLIC_HOST>:8443`. The engine and the web UI accept state changes only from the origins docker-compose puts in `WEB_ORIGINS` (`http://localhost:3000`, `http://127.0.0.1:3000` and `https://<PMX_PUBLIC_HOST>` with and without `:8443`). Caddy sends the `pmx_proxy_hop` secret as `X-Pmx-Hop` and replaces any value a client sends, so the web UI passes the client's address on to the engine (for lockout per IP and the audit log) only for requests that came through Caddy.

## LDAP

Directory users can sign in with their directory user name and password; their directory groups decide their role. Built in Phase 14 (in review). An admin sets it up under **Settings > Authentication and LDAP** (`/settings/authentication`). Viewers cannot see these settings.

**What you need first**

- An LDAPS endpoint (`ldaps://`, usually port 636), or an LDAP endpoint that supports StartTLS. Plain LDAP is refused.
- The CA certificate (PEM) that signed the directory servers' certificates. Only the bundle you upload is trusted, the server's host name must match its certificate, and TLS 1.2 is the minimum.
- A service account with read access to the users and groups, for example `cn=svc-parsemaxxing,ou=service,dc=acme,dc=example`, and its password (the bind password).
- Your own local admin password. You type it again when you change the servers or the CA bundle.

**Order of the steps**

1. **Upload the CA bundle** with the bind password. The bind password is write-only: it goes into the vault and is never shown again, here or anywhere, and never written to logs or the audit log.
2. **Add the servers** in the order to try them, for example `ldaps://ldap1.acme.example:636`, then `ldap://ldap2.acme.example:389` with StartTLS on. Save with the bind password and your own password. If a server cannot be reached (network or TLS), the next one is tried; a refused password is an answer and is not retried elsewhere. Failover never falls back to plain LDAP.
3. **Fill in the search settings:** the bind DN, the user search base (for example `ou=people,dc=acme,dc=example`), the user filter, the user name attribute and the display name attribute.
4. **Choose the membership mode** and, except for `memberOf`, the group search base (for example `ou=groups,dc=acme,dc=example`).
5. **Map groups to roles.** At least one mapping is needed.
6. **Test connection**, then **Test a user lookup** with a real directory user name.
7. Turn on **Let directory users sign in** and save.

Changing the servers or the CA bundle signs every directory user out, and so does turning LDAP off. The audit log records the new server URLs.

**User filter.** One parenthesised filter with `{username}` 1 to 4 times. Parsemaxxing escapes what the user types (RFC 4515) before it goes into the filter. The search must find exactly one entry, otherwise sign-in fails.

| Directory | User filter | User name attribute |
| --- | --- | --- |
| OpenLDAP | `(uid={username})` (default) | `uid` |
| Active Directory, short name | `(&(objectClass=user)(sAMAccountName={username}))` | `sAMAccountName` |
| Active Directory, `user@acme.example` | `(userPrincipalName={username})` | `userPrincipalName` |

**Membership modes**

| Mode | What it reads | Group search base |
| --- | --- | --- |
| `memberOf` on the user | The user's `memberOf` values | Not needed |
| `member` on the group | Groups under the group search base whose `member` holds the user's DN. With **Follow groups inside groups**, groups in groups up to 8 levels and 1000 groups | Needed |
| Active Directory nested groups | Every group the user is in, directly or through other groups (`LDAP_MATCHING_RULE_IN_CHAIN`). Tested against a mock only, not a real Active Directory | Needed |

**Group to role mapping.** Each row is a group DN and a role, for example `cn=pmx-admins,ou=groups,dc=acme,dc=example` → Admin and `cn=soc-analysts,ou=groups,dc=acme,dc=example` → Viewer. A user in several mapped groups gets the highest role. **A user in no mapped group cannot sign in.** The role is read again at every sign-in, and a directory session lasts at most **Directory session length** (`ldap.session_max_hours`, default 12 hours, at most 24) or the absolute timeout, whichever is shorter. So a group removal takes effect at the next sign-in, or at the end of that time.

**Tests.** Test connection shows each step per server: connect, TLS, certificate, bind. Test a user lookup shows the DN found, the mapped groups matched and the resulting role, never any other attribute or a password. Both use the saved settings and are written to the audit log.

**MFA.** "Require MFA for admins" also covers directory admins. **Require MFA for directory users** makes every directory user enrol TOTP in Parsemaxxing.

**What directory users cannot do.** Create API tokens (a token would keep its role up to 90 days without a group check), change a password in Parsemaxxing, or have their role set by hand. A directory user name equal to a local account's name is refused. `parsemaxxing admin reset` resets local accounts only.

**Break-glass.** A user name that is a local account is always checked locally and never sent to the directory, so local admins can sign in while the directory is down. Keep at least one local admin with MFA. Only local admins count for "keep one active admin". The sign-in page does not say the directory is down (that would show which names are local); a directory outage is in the audit log and does not count toward lockout.

## Usage

**Web UI** (http://localhost:3000)
1. **New run:** upload a sample log from one source (JSON, key=value, syslog or CSV; at least 50 events, at most 10 MB). That is all that is needed; vendor, product and timezone are optional. Or choose a promoted TA to update it for a new log format.
2. **Profile review:** confirm or correct what the Profiler found (vendor, product, sourcetype, timezone), with field coverage shown. Skippable, except when the timestamps carry no timezone and none was given: nothing in the file can prove which zone they are in, so the run asks.
3. **Run workspace:** the "Now" banner names the agent at work; the phase rail opens any phase and attempt (`/runs/<job>?phase=extraction&attempt=2`). Each attempt shows the proposal, the guardrail gate's verdict, Splunk's checks (expected vs actual, failing events) and what changed since the previous attempt. The activity feed is grouped by phase and attempt.
4. **Approval report:** CIM scores, attempts per phase and holdout; how the run was validated (against known answers, or mechanically); the decisions the agents made (how the timestamp is read, with the first event's result; field meanings; each source value → CIM value with its count), which are what you vouch for when you approve; raw vs parsed with one colour per field and a CIM view; the configuration as the `.conf` files themselves. Approve (bound to the package's SHA-256, with a second confirmation), reject, or download the `.tgz`. The "Masked regression set" section shows the masked samples that will be kept with the version, or why there are none.
5. **Add-ons:** every registered add-on with its versions newest first and a lineage tree. A version page lists its files (open one to read it), downloads the package with its `SHA256SUMS` (the browser checks the hash), and, for admins, deprecates it with a reason or reverts the sandbox to it. Reverting keeps every newer version; roll forward the same way. Compare any two versions at `/addons/<app>/compare?from=1.0.0&to=1.2.0`. Reverting a production environment and comparing with what an environment runs are planned (Phase 18).

**CLI**
```bash
.venv/bin/parsemaxxing run engine/parsemaxxing/generator/fixtures/acme_vpn.json --vendor acme --product vpn --token-file ~/.pmx-token
.venv/bin/parsemaxxing update TA-parsemaxxing-acme-fw new_format.log --token-file ~/.pmx-token
.venv/bin/parsemaxxing approve <job> --sha256 <hash> --token-file ~/.pmx-token && .venv/bin/parsemaxxing promote <job> --token-file ~/.pmx-token
```
Add-on versions (through the API with your token; reads work with a viewer token, `rollback` needs an admin):
```bash
.venv/bin/parsemaxxing versions TA-parsemaxxing-acme-fw --token-file ~/.pmx-token
.venv/bin/parsemaxxing show TA-parsemaxxing-acme-fw 1.1.0 default/props.conf --token-file ~/.pmx-token
.venv/bin/parsemaxxing diff TA-parsemaxxing-acme-fw 1.0.0 1.2.0 --file default/props.conf --token-file ~/.pmx-token
.venv/bin/parsemaxxing download TA-parsemaxxing-acme-fw 1.1.0 --out ./pkgs --token-file ~/.pmx-token   # checks the hash, writes SHA256SUMS
.venv/bin/parsemaxxing rollback lab TA-parsemaxxing-acme-fw 1.0.0 --token-file ~/.pmx-token            # sandbox only; --confirm 1.0.0 if deprecated
```
`approve --masked-sha256 <hash>` keeps the masked regression set you reviewed (its hash is on the approval report). These commands go through the engine API with an admin API token ([API token for the CLI](#api-token-for-the-cli)); `run`, `update` and `promote` wait for the engine's workers and print each attempt, check and the CIM score. A refusal prints the engine's message and request id and exits with code 4. `status`, `tas` and the host-only commands (`migrate`, `admin reset`, `setup-token`, `secrets rotate-kek`, `settings import-env`, `ledger verify`, `backup`, `restore`) use the database directly. `run --local` runs the pipeline without API and database.

## Running tests and security checks

```bash
make test      # pytest (engine and repo tooling), then the web build and Playwright end-to-end tests
make lint      # all pre-commit hooks (ruff, gitleaks, file checks), then ESLint and TypeScript
make security  # bandit, semgrep, pip-audit, npm audit, gitleaks over full git history
```

| Other targets | Does |
| --- | --- |
| `make secrets` | Create `.env` and the Docker secrets in `secrets/` if missing (needs Docker) |
| `make setup-token` | Print a new one-time setup token from the running engine ([Create the first admin](#create-the-first-admin)) |
| `make e2e` | Web build and Playwright end-to-end tests only |
| `make lock` | Regenerate `engine/requirements.lock` with hashes, from releases older than `BEFORE` (default 2026-11-04); needs `uv` |
| `make digests` | Show where each pinned image tag points now; `make digests WRITE=1` updates the files |
| `make sbom` | CycloneDX SBOM per built image into `sbom/` (Syft) |
| `make scan` | Trivy scan of the built images, failing on fixable HIGH or CRITICAL findings (`.trivyignore` holds reviewed exceptions) |
| `make backup`, `make restore`, `make restore-test` | [Backups](#backups) |
| `make ldap-test` | The LDAP integration tests against a real OpenLDAP container built from `engine/tests/auth/openldap/` (needs Docker; fails instead of skipping without it). `make test` leaves them out |

`make setup` creates `.env` and `secrets/` first, so it needs Docker running.

`make security` needs `gitleaks` and `semgrep` on your PATH:

```bash
brew install gitleaks          # or: go install github.com/zricethezav/gitleaks/v8@v8.30.1
pipx install semgrep           # kept out of the project venv to avoid dependency clashes
```

CI runs `make lint`, `make test` and `make security` on every pull request and on pushes to `main`, plus three more jobs: `images` (builds the engine and web images, keeps an SBOM per image as an artifact for 30 days, runs the Trivy scan), `restore-test` and `ldap-test`. Any failure fails the build.

## Project structure

```
.
├── engine/                  Python backend (package: parsemaxxing)
│   ├── parsemaxxing/
│   │   ├── api/             FastAPI routes, upload checks and the SSE stream (built)
│   │   ├── orchestrator/    three-stage run loop, workers, approval and promotion (built)
│   │   ├── agents/          Profiler, Index-time, Extraction, CIM mapper: prompts and schemas (built)
│   │   ├── llm/             provider adapters, per-agent routing, probe, egress check, budgets (built)
│   │   ├── tools/           lab probes, Splunk client, search guard, test_regex (built)
│   │   ├── guardrails/      index-time and search-time gates, final package gate, adversarial suite (built)
│   │   ├── validator/       index-time, extraction and CIM checks (built)
│   │   ├── ta_builder/      escaping conf writer, naming, .tgz packaging (built)
│   │   ├── ledger/          PostgreSQL job queue, append-only hash-chained ledger, encrypted backups (built)
│   │   ├── settings/        typed, versioned settings with history and import (built)
│   │   ├── secrets/         the vault: AES-256-GCM envelope encryption under the KEK (built)
│   │   ├── auth/            local accounts, sessions, MFA, API tokens, route policy, audit, LDAP (built)
│   │   ├── environments/    customers, environments, nodes, discovery, connection tests, versions (built)
│   │   ├── ta_store/        write-once add-on package store, package viewer, version compare (built)
│   │   ├── masking/         masker for masked regression sets (built; at the LLM client planned)
│   │   ├── cim_spec/        CIM library reader, catalog, fit score; bundled CIM 8.7.0 test catalog (built)
│   │   ├── formats/         format detection, safe XML, JSON and CSV parsing (built)
│   │   └── generator/       synthetic logs for every format + truth manifests; fixtures/ (built)
│   └── tests/               engine tests
├── web/                     Next.js + shadcn/ui UI (built)
├── docs/                    design.md (source of truth), setup.md, features.md, threat-model.md,
│                            lab-findings.md, build-plan.md, build-log.md, knowledge-sources.md, formats.md
├── scripts/                 one-command setup (up.sh, Splunk bootstrap, make_secrets.py), backups,
│                            image checks, the TCP relay, the Caddyfile, first run, commit-msg hook
├── secrets/                 Docker secrets: KEK, database passwords, proxy hop secret (git-ignored, made by make secrets)
├── lab/                     licensed add-ons you download (CIM); git-ignored packages
├── demo/                    repeatable scenario scripts
├── tests/                   repo tooling tests
├── .claude/                 project settings and subagents for Claude Code
├── .github/workflows/       CI
├── docker-compose.yml       Splunk Enterprise, PostgreSQL, engine, web, relays; cli and https profiles
├── Makefile                 setup, env, secrets, up, first-run, down, logs, test, e2e, lint, security,
│                            lock, digests, sbom, scan, backup, restore, restore-test
└── .env.example             bootstrap values and v1 overrides, placeholders only
```

## Troubleshooting

- **Splunk is slow to start.** The first start takes several minutes while the container provisions itself. Follow it with `make logs` (or `docker compose logs -f splunk`). Wait for `docker compose ps` to show `healthy`.
- **Splunk exits right away mentioning the license or general terms.** `SPLUNK_START_ARGS=--accept-license` and `SPLUNK_GENERAL_TERMS=--accept-sgt-current-at-splunk-com` must both be set in `.env`. Setting them means you accept the Splunk license and terms.
- **Splunk rejects the admin password.** `SPLUNK_PASSWORD` needs at least 8 characters. If you change it after the first start, the old password stays in the `splunk-etc` volume. Run `docker compose down -v` to reset, which **deletes all Splunk and PostgreSQL data**.
- **`the KV store is not ready`.** Splunk's tokens need its KV store. `make up` waits 5 minutes for it; run `make up` again, and if it repeats, read `docker compose logs splunk`.
- **Port already in use.** Change `SPLUNK_WEB_PORT` or `WEB_PORT` in `.env`, then run `make down && make up`.
- **`required variable ... is missing a value`.** A required `.env` value is empty or missing. Compare your `.env` with `.env.example`.
- **`FAILED: the CIM add-on is not installed`.** `lab/` has no CIM package, or more than one. See [Step 4](#step-4-add-the-splunk-cim-add-on), then run `make up` again.
- **`docker compose` refuses the engine's volumes, naming `subpath`.** Docker Engine is older than 26 or Compose older than 2.23.1; the engine's spec mounts need both ([Step 1](#step-1-install-the-tools)).
- **"Upload Splunk_SA_CIM <version>, the version installed in <environment>".** CIM checks need that exact version in **Environments → CIM library** ([CIM library](#cim-library)). Parsing stages still run. The approval report says "bundled test catalog" instead when `cim.library_required` is false.
- **"key check skipped: no spec bundle for Splunk <version>".** Collect or upload a spec bundle for that version ([Spec bundles](#spec-bundles)).
- **"Couldn't collect from lab" / the read-only mount isn't set up** (409 from `POST /specs/collect`). `PARSEMAXXING_SPLUNK_SPECS_DIR` is not set or not mounted; with Docker run `make up` again, or upload a bundle instead.
- **A CIM upload is refused with `checksum_mismatch`.** The file's SHA-256 differs from the one you pasted. Download the package from Splunkbase again.
- **`permission denied while trying to connect to the docker API`.** Your user can't reach Docker yet. See [Step 2](#step-2-let-your-user-run-docker), and remember to log out and back in.
- **`open .env: permission denied`.** `.env` is owned by root, usually from an older `sudo make up`. Run `sudo chown "$USER":"$USER" .env`.
- **"This run cannot start: agent … provider … is hosted, and hosted models are not allowed by …"** (HTTP 409 from the upload, `make first-run` or a `demo/` script). The data policy forbids hosted models, which is the default. Allow them in **Settings → Data policies** (synthetic logs only) or assign an on-prem provider ([LLM providers and the data policy](#llm-providers-and-the-data-policy)).
- **"This run cannot start: only the sandbox lab runs jobs in this version."** The upload named another sandbox. Use `lab` (the default) until runs on other sandboxes are built.
- **A run with no customer is refused, but the platform allows hosted models.** Some environment or client forbids them, and a run without a customer is checked against every stored policy. Pick the customer in **New run**, or use an on-prem provider.
- **A node test fails at `tls`.** The node's certificate does not chain to its CA bundle, or its host name does not match the management URL. Upload the CA in the node dialog, or use the host name the certificate names. **A node test stops with "the node answered too slowly".** One test may take 30 s at most; check the network path to port 8089.
- **"this address is not allowed for a Splunk node".** The management URL resolves to a loopback, link-local, cloud metadata or other reserved address. Use the node's real address.
- **"This run cannot start: … has not passed a test"** or **"no provider assigned"**. Run **Test** on that provider in Settings → LLM providers and agents, then assign it.
- **A run waits and does not move.** Check Settings → Budgets: when the daily token budget or the daily cost cap is reached, workers stop claiming runs and making model calls until the next UTC day (the run itself does not show the reason yet). The kill switch has the same effect and shows a banner.
- **`make first-run` ends with `error`.** Read the reason with `docker compose logs --tail=40 engine`. Running `make first-run` again starts a new run.
- **The engine logs 401 from Splunk.** The service tokens last 7 days. Run `make up` again: it replaces all three in `.env`, and a token set in `.env` wins over the vault ([Settings and secrets](#settings-and-secrets)).
- **`could not hand the secret files to uid 10001: is Docker running?`** `make secrets` (also run by `make setup` and `make up`) needs Docker. Start it, or use `DOCKER="sudo docker"`.
- **`secrets/... is not a regular file: fix it by hand`.** Something other than a plain file sits at that path in `secrets/` (a link or a folder). Move it away; `make secrets` then creates a new one. Never do this to `pmx_kek` if the vault holds secrets: restore it from your KEK backup instead.
- **`refused:` from `rotate-kek` or `import-env` about the KEK.** The KEK file must be a regular file with no group or other permissions, one line of base64 of 32 bytes. Run the command with `sudo` and `PARSEMAXXING_KEK_FILE=secrets/pmx_kek`. A KEK that does not match the vault is refused: use the one you backed up.
- **The host CLI cannot reach PostgreSQL.** It is published only with the `cli` profile: `docker compose --profile cli up -d postgres-cli`.
- **`no backup recipients` or `not an age public key`.** Put your `age1...` public key in the recipients file ([Backups](#backups)).
- **The setup page says the token is not valid.** Tokens last 60 minutes and work once. Run `make setup-token` for a new one.
- **Signing in returns to the sign-in page.** The browser dropped the `__Host-pmx_session` cookie. Safari does this on plain `http://localhost`, and every browser does it on plain http with another host name: use Chromium, Chrome, Edge or Firefox on `http://localhost:3000`, or the [`https` profile](#https).
- **"Too many attempts. Try again in N minutes."** 5 failures for one user name, or 20 from one IP, lock sign-in for 60 seconds, doubling up to 15 minutes. Wait, or clear it with `parsemaxxing admin reset <user name>` ([Create the first admin](#create-the-first-admin)). Anyone can lock a known user name this way for up to 15 minutes (threat model R23).
- **"Enter the bind password again when you change servers or the CA bundle."** Changing either needs the bind password and your own password in the same save ([LDAP](#ldap)).
- **Test connection fails at the certificate step.** The server's certificate does not chain to the uploaded CA bundle, or its host name does not match the server URL. Upload the right CA, or use the host name the certificate names.
- **A directory user gets "Sign-in failed".** Run Test a user lookup with that name. "Not found" or more than one entry: fix the user search base or the filter. Found but no role: add one of the user's groups to the mapping. The audit log records the reason (for example `not_found`, `ambiguous` or `no_group`).
- **`no API token: set PARSEMAXXING_API_TOKEN or pass --token-file`.** Create a token ([API token for the CLI](#api-token-for-the-cli)). A token file readable by group or others, or a link, is refused.
- **`make first-run` or a `demo/` script fails with HTTP 401 or asks for `PARSEMAXXING_API_TOKEN`.** Create an admin API token under Settings > API tokens, save it with mode 0600, and `export PARSEMAXXING_API_TOKEN=$(cat ~/.pmx-token)`.
- **Model API errors** (the run ends with the error class and status; **Test** on the provider shows the same per mode):
  - 401/403: check the provider's API key (or `LLM_API_KEY` for the default provider).
  - 404: check the base URL and the model (or `LLM_BASE_URL` and `LLM_MODEL`).
  - 429: you hit a rate limit or used up your credits. Check the spend limit on your Meta billing page.
