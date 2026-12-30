"""Which permissions make a second factor mandatory."""

import pytest

from openflow.core.mfa_policy import (
    MFA_REQUIRED_PERMISSIONS,
    MfaPolicy,
    grants_require_mfa,
    requires_mfa,
)
from openflow.core.permissions import REGISTRY
from openflow.services.roles import PRESET_ROLES


def test_presets_that_must_use_mfa() -> None:
    """Exactly the owner, HR admin and recruiter presets hold a listed permission."""
    required = {key for key, preset in PRESET_ROLES.items() if grants_require_mfa(preset.grants)}
    assert required == {"owner", "hr_admin", "recruiter"}


def test_listed_permissions_exist() -> None:
    """A typo in the list would silently protect nothing."""
    assert set(REGISTRY) >= MFA_REQUIRED_PERMISSIONS


def test_any_scope_counts() -> None:
    """A narrow scope of a listed permission still requires the second factor."""
    assert grants_require_mfa({"candidate.export": "own"}) is True


def test_unlisted_grants_do_not_count() -> None:
    """Ordinary permissions never require it, nor does an empty set."""
    assert grants_require_mfa({"job.view": "all"}) is False
    assert grants_require_mfa({}) is False


def test_the_user_list_requires_mfa() -> None:
    """It shows who has no MFA and the contact addresses."""
    assert grants_require_mfa({"user.view": "all"}) is True


@pytest.mark.parametrize(
    ("policy", "privileged", "plain"),
    [("roles", True, False), ("required", True, True), ("not_required", False, False)],
)
def test_the_setting_decides_over_the_roles(
    policy: MfaPolicy, privileged: bool, plain: bool
) -> None:
    """Only "roles" looks at the permissions."""
    assert requires_mfa(policy, {"user.view": "all"}) is privileged
    assert requires_mfa(policy, {"job.view": "all"}) is plain
