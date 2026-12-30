"""Who must use a second sign-in factor: the user's own setting, or their permissions."""

from collections.abc import Mapping
from typing import Literal

from openflow.core.permissions import Scope

# A user's setting: "roles" lets their permissions decide, the others hold whatever they are.
MfaPolicy = Literal["roles", "required", "not_required"]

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


def requires_mfa(policy: MfaPolicy, grants: Mapping[str, Scope]) -> bool:
    """Whether a user with this setting and these grants must use a second factor."""
    if policy == "roles":
        return grants_require_mfa(grants)
    return policy == "required"
