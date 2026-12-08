# masking

Masking for masked regression sets (design 7.10 table, 7.19). Phase 17b builds the minimum; Phase 21 adds the vault
key, the encrypted map and the LLM choke point.

- `mask_lines(lines, key) -> list[str]`: pseudonyms from HMAC-SHA256 with the caller's key (at least 16 bytes; a fresh
  random key per regression set, discarded after; no map is stored). Same value, same key -> same fake value.
- The secret pass repeats until nothing changes (at most 5 rounds, then the whole line is redacted), because one
  placeholder can give a glued-on token a new word boundary. A redacted value never becomes a pseudonym.
- `secret_scan(text) -> list[str]`: finding kinds only, never values; empty means clean. It reuses the masker's
  secret patterns, so it is not an independent check on its own.
- `survivors(original, masked, allow) -> list[str]`: the independent, fail-closed check. It does not use the masker's
  patterns. It reports `"line L col C"` (1-based, in the masked text, never the value) for every token
  (Unicode `\w+`, so Arabic, Cyrillic, CJK and Hangul names count) of 3+ characters (2+ when not ASCII) with a letter that appears in both texts (case-insensitive), unless it is:
  - a field name without a digit (followed by `=`, a quoted JSON key, or an XML tag); a key with a digit
    (`{"acmedc01": ...}`, `?acmeuser7=1`) is checked like any other token unless it is in `allow`;
  - on the fixed keyword list (log levels, outcomes, auth and network words, protocols and methods, user-agent
    products, common web path words, months, days, `redacted`, `example`, `com`, `net`, `org`);
  - in `allow` (the engine passes the package's own sourcetype, stanza names, conf keys and values);
  - a placeholder word the masker writes (`host`, `user`, `dom`, `redacted`, `xx...`); pseudonyms themselves need no
    exemption because they never appear in the original;
  - a timestamp piece (digits with one `T` or `Z`, e.g. `20T08`, `000Z`);
  - a short id (at most 4 characters with at most one letter, e.g. `r11`, `X11`).

  Documentation domains and addresses (`*.example.com/.net/.org`, 192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24,
  2001:db8::/32) are removed from both texts before comparing: they are fake by definition. Anything else counts as a
  survivor, including plain words and bare `Key:` labels. Digit-only tokens are never reported (timestamps and counts
  survive by design), so phone, card and SSN numbers rely on `mask_lines`. Every generator fixture masks to an empty
  result (tested).

| Rule | Catches | Becomes |
| --- | --- | --- |
| Private key block | `-----BEGIN ... PRIVATE KEY-----` to `END`, across lines | every line `[REDACTED]` |
| JWT | `eyJ...` three dot-separated base64url parts | `[REDACTED]` |
| Cloud keys | AWS `AKIA`/`ASIA`, GitHub `gh[pousr]_`, Slack `xox?-`, Google `AIza`, `sk-` keys | `[REDACTED]` |
| Authorization | `Authorization`/`Proxy-Authorization` value incl. scheme, bare, quoted or JSON (`"Authorization": "Bearer x"`) | `[REDACTED]` |
| URL credentials | `scheme://user:password@host` | `scheme://[REDACTED]:[REDACTED]@host-<n>.example.com` |
| Secret keys | value after a key containing password, passwd, pwd, passphrase, secret, token, api_key, access_key, private_key, credential, or the exact key `pass` (`=` or `:`, quoted or JSON) | `[REDACTED]` (quotes kept) |
| XML secrets | text of an element whose name has one of those words (`<password>v</password>`) or of an element with such a `Name` attribute (`<Data Name='token'>v</Data>`) | `[REDACTED]` |
| High entropy | tokens of 32+ base64/url chars with letters and digits, entropy over 4.3 bits (hex digests and UUIDs stay) | `[REDACTED]` |
| Email | `local@domain.tld` | `user<n>@example.com` |
| MAC | six hex pairs with `:` or `-` | six pseudonymous pairs, same separator and case |
| IPv6 | valid IPv6 addresses, IPv4-mapped included (`::ffff:192.0.2.1`); timestamps rejected by `ipaddress` | address in `2001:db8::/32` |
| IPv4 | valid dotted quads | address in `198.18.0.0/15` |
| User keys | value after user, username, user_name, uid, login, account, account_name, AccountName, `Account Name:`, src_user, dest_user, suser, duser, TargetUserName, SubjectUserName; a quoted value is masked whole (`user="alice smith"`) | `user<n>` (quotes kept) |
| Host keys | short name after host, hostname, dvc, src_host, dest_host, shost, dhost, computer, ComputerName, workstation, WorkstationName, src_nt_host, dest_nt_host | `host-<n>` |
| Hostnames | FQDNs (file names with common extensions kept) | `host-<n>.example.com` |
| Syslog host | the host after an RFC 3164 (`<pri>Mon dd hh:mm:ss`) or RFC 5424 / ISO timestamp header | `host-<n>` |
| URL query values | every value after `?key=` or `&key=` | same shape: digits, letters (case kept) from HMAC, punctuation kept |
| Hex runs, UUIDs | 16+ hex chars with at least one letter; 8-4-4-4-12 UUIDs | same length and format, HMAC hex, case kept |
| Card numbers | 13-19 digits (spaces or dashes allowed) starting 3-6, Luhn valid (epoch milliseconds start with 1) | same shape |
| Phone numbers, SSN | `+<cc>` international, `(nnn) nnn-nnnn` / `nnn-nnn-nnnn`, `nnn-nn-nnnn` | same shape |
| Path users | `C:\Users\<u>`, `/home/<u>`, `/Users/<u>` | `user<n>` |
| Domain users | `DOMAIN\user` (not after `\` or `:`) | `dom<n>\user<n>` |
| CSV columns | in a header-less CSV line (3+ commas, no quotes, no `=`), a column holding one bare word that is not a keyword | `id<n>` |
| SSH users | `for [invalid user] <u> from`, `Invalid user <u> from` | `user<n>` |
| Unlabelled scheme tokens | `basic`/`bearer` then a token of 8+ chars with a digit or `+/=` | `[REDACTED]` |
| Password in prose | `password`/`pwd`/`pw`/`pass` (optionally `is`/`to`) then a value with a digit or symbol | `[REDACTED]` |
| Strict pass | quoted values of 24+ chars containing whitespace, and unquoted values with whitespace after msg, message, reason, description, desc, text, detail(s), comment, summary (up to the next `key=` or the line end) | letters -> `x`, same length; digits, punctuation, month/day names kept |

Timestamps, numbers, field names and structure are kept. Shortcut: unlabelled free text (no message-style key) is
not covered by the strict pass; `survivors` reports what is left there.
