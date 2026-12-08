"""Masking for masked regression sets (design 7.10 table, 7.19). Minimal Phase 17b version:
a per-call HMAC key, no stored map; Phase 21 adds the vault key and the map."""

from parsemaxxing.masking.mask import PLACEHOLDER, mask_lines, secret_scan, survivors

__all__ = ["PLACEHOLDER", "mask_lines", "secret_scan", "survivors"]
