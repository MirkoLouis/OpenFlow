"""Which permissions make a second sign-in factor mandatory."""

from collections.abc import Mapping

from openflow.core.permissions import Scope

# Keys, never role names: a custom role holding one of these needs MFA too.
MFA_REQUIRED_PERMISSIONS: frozenset[str] = frozenset(
    {
        # The list shows who has no MFA, and contact addresses.
        "user.view",
        "user.invite",
        "user.deactivate",
        "role.manage",
        "org.settings",
        "integration.manage",
        "backup.run",
        "data_retention.manage",
        "candidate.export",
        "report.export",
    }
)


def grants_require_mfa(grants: Mapping[str, Scope]) -> bool:
    """Whether any listed permission is granted, at whatever scope."""
    return not MFA_REQUIRED_PERMISSIONS.isdisjoint(grants)
