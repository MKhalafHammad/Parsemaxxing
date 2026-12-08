"""Settings service (design 7.5). See README.md for the interface."""

from parsemaxxing.settings.groups import (
    AuthSettings,
    BackupSettings,
    CimSettings,
    DataPolicySettings,
    IngestSettings,
    LdapSettings,
    LlmSettings,
    RunSettings,
    SplunkSettings,
    UiSettings,
)
from parsemaxxing.settings.model import (
    PLATFORM,
    Scope,
    SecretRef,
    SettingsError,
    SettingsGroup,
    setting,
)
from parsemaxxing.settings.service import Change, ConflictError, Effective, SettingsService

__all__ = [
    "PLATFORM",
    "AuthSettings",
    "BackupSettings",
    "Change",
    "CimSettings",
    "ConflictError",
    "DataPolicySettings",
    "Effective",
    "IngestSettings",
    "LdapSettings",
    "LlmSettings",
    "RunSettings",
    "Scope",
    "SecretRef",
    "SettingsError",
    "SettingsGroup",
    "SettingsService",
    "SplunkSettings",
    "UiSettings",
    "setting",
]
