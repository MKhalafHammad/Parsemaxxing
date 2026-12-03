# environments

Environments, customers and topology (design 7.1, D10, D11; threats T16, T18.3). The modules
below are pure functions with no database; `store.py` (engine) holds the tables and calls them.

| Module | What it does |
| --- | --- |
| `versions.py` | Supported Splunk Enterprise versions (10.2 and later) and the CIM compatibility table: `unsupported`, `cim_minimum`, `cim_problem`, `mismatch`. The one place in code for both; the lab probes read it too. |
| `net.py` | `check_url`: https management URLs only, no user info, query or path; refuses loopback, link-local (169.254.169.254, fe80::/10), unspecified, multicast and reserved addresses, 0.0.0.0/8, cloud metadata (`fd00:ec2::254`, 100.100.100.200), 192.0.0.0/24 and 198.18.0.0/15, an IPv4 address embedded in an IPv4-mapped, 6to4 or Teredo IPv6 address, numeric host forms such as `2130706433`, and any name that resolves to one. Private ranges are allowed. |
| `connectivity.py` | `check_node`: dns, tcp, tls, auth, capabilities, version, roles, token_expiry. Connects to the checked address (pinned), TLS 1.2 or later verified by default, redirects refused, short messages only. 10 s per socket operation and 30 s for a whole check or discovery; bodies read in 64 KiB chunks and refused over 2 MB; names and versions from the node are bounded. The `Transport` class is the network side; tests replace it. |
| `topology.py` | `discover`: proposals from one entry node (server info and roles, SHC members and deployer, cluster manager and peers, search peers, deployment server clients that report a full Splunk package). Nothing is stored; the admin confirms each proposal. A deployment server client's host name is what the client reports, so the UI marks it "Reported by the node, not verified" and no token is ever stored on it from discovery. |
| `tenant.py` | MSP shared environments: `allowlist` from the `<client>` index pattern plus exceptions, `tenant_search` (code-owned base search on one allowlisted index, pipeline through `tools/search_guard.py`, no `index` terms in the pipeline), `conflicts` (two customers whose allowlists can match the same index). No entry may name or match a shared index (`SHARED`: `main`, `summary`, `notable`, `risk`, ...); `_` indexes are refused by the entry pattern. Built and adversarially tested; no production search calls it yet. |
| `service_accounts.py` | `role_script(env_id, indexes, deploy)`: a bash script the Splunk admin runs to create `parsemaxxing_read` (search on `indexes` and `_internal`) and optionally `parsemaxxing_deploy` (searches no index), with a 90-day token each. No secret in it; passwords are prompted and reach curl on stdin. Parsemaxxing never runs it. |
| `store.py` (engine) | The tables of migration 011: customers, environments, clients of a shared environment, nodes, credentials (vault secret ids only), health inputs and `job_scopes` (the data-policy scopes of a job). Every node and credential lookup takes its environment; a credential's vault scope comes from its own node (`node_scope`). `SANDBOX_ONLY`: only `lab` runs jobs until the worker builds a Splunk client per sandbox. |

Open lab questions behind current values: the read role's capabilities (Q16), the deploy role's
(Q12), role lists per topology shape (Q13) and how a deployment client reports its package
(Q14). Each is marked in code where it is used.

Invariants:
- Tokens and CA bundles are vault secrets in the node's own scope (the environment, or the client in a shared environment); a node or credential of another environment is never found.
- Nothing connects to an admin-supplied or Splunk-reported URL before `net.check_url` accepts it; redirects are never followed.
- Discovery stores nothing; a confirmed discovery puts its token only on the entry node.
- The read role keeps `_internal` and the capabilities `list_all_objects` and `rest_properties_get` until Q16 is answered (threat model R34).

Tests: `engine/tests/environments/` (no Splunk, no database), `engine/tests/api/test_environments_api.py` and `test_environments_acceptance.py` (PostgreSQL), and the tenant cases in `engine/tests/adversarial/test_adversarial.py`.
