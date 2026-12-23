"""Which permissions make a second factor mandatory."""

from openflow.core.mfa_policy import MFA_REQUIRED_PERMISSIONS, grants_require_mfa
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
