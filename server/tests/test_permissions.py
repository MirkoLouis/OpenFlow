"""Tests for the permission registry, dependency expansion and principal scope rules."""

from uuid import uuid4

import pytest

from openflow.core.authz import Principal, merge_widest_scope, require
from openflow.core.errors import AppError
from openflow.core.permissions import REGISTRY, expand_dependencies

EXPECTED_AREA_COUNTS = {
    "Jobs": 7,
    "Candidates": 8,
    "Applications": 7,
    "Evaluations": 4,
    "Communication": 3,
    "Documents": 5,
    "Process setup": 7,
    "Reports": 2,
    "Administration": 9,
    "Operations": 2,
}


def test_registry_dependencies_exist() -> None:
    """Every declared dependency must itself be a registered permission."""
    for permission in REGISTRY.values():
        assert set(permission.depends_on) <= REGISTRY.keys()


def test_registry_has_blueprint_catalog() -> None:
    """The registry holds exactly the blueprint catalog plus template.manage."""
    assert {
        "application.move",
        "application.override_gate",
        "evaluation.view_others",
        "template.manage",
        "role.manage",
        "audit_log.view",
    } <= REGISTRY.keys()
    assert len(REGISTRY) == 54


@pytest.mark.parametrize("key", ["user.invite", "user.deactivate", "role.manage"])
def test_changing_users_or_roles_needs_the_user_list(key: str) -> None:
    """Whoever may invite, deactivate or manage roles can also see the users."""
    assert REGISTRY[key].depends_on == ("user.view",)
    assert expand_dependencies({key}) == {key, "user.view"}


def test_user_view_registered() -> None:
    """user.view is an Administration permission without prerequisites."""
    assert REGISTRY["user.view"].area == "Administration"
    assert REGISTRY["user.view"].label == "View users"
    assert REGISTRY["user.view"].depends_on == ()


def test_registry_area_counts() -> None:
    """Each area has the number of permissions listed in the blueprint."""
    counts: dict[str, int] = {}
    for permission in REGISTRY.values():
        counts[permission.area] = counts.get(permission.area, 0) + 1
    assert counts == EXPECTED_AREA_COUNTS


def test_registry_keys_match_entries_and_have_text() -> None:
    """Dict keys equal permission keys and every entry has a label and description."""
    for key, permission in REGISTRY.items():
        assert permission.key == key
        assert permission.label
        assert permission.description


def test_expand_dependencies() -> None:
    """Expanding a verb permission pulls in its view permission."""
    assert expand_dependencies({"application.move"}) == {"application.move", "application.view"}


def test_expand_dependencies_explicit_rules() -> None:
    """The explicit rules and the rule's limit (no sibling view) are honored."""
    assert expand_dependencies({"candidate.view_sensitive"}) == {
        "candidate.view_sensitive",
        "candidate.view",
    }
    assert expand_dependencies({"evaluation.view_others"}) == {
        "evaluation.view_others",
        "evaluation.view_own",
    }
    # message has no message.view, so no implicit dependency exists.
    assert expand_dependencies({"message.send"}) == {"message.send"}


def test_expand_dependencies_rejects_unknown_key() -> None:
    """Unknown keys are an error, not silently dropped."""
    with pytest.raises(AppError):
        expand_dependencies({"nope.nothing"})


def test_widest_scope_wins() -> None:
    """When several roles grant one key, all beats assigned beats own."""
    assert merge_widest_scope("own", "all") == "all"
    assert merge_widest_scope("all", "own") == "all"
    assert merge_widest_scope("own", "assigned") == "assigned"


def test_principal_has_and_scope() -> None:
    """has() and scope() reflect the granted keys."""
    principal = Principal(uuid4(), uuid4(), frozenset({"viewer"}), {"job.view": "own"})
    assert principal.has("job.view")
    assert principal.scope("job.view") == "own"
    assert not principal.has("job.edit")
    assert principal.scope("job.edit") is None


def test_require_rejects_unknown_key_at_definition_time() -> None:
    """A typo in a permission key fails when the route is defined, not when it is hit."""
    with pytest.raises(AppError):
        require("job.vieww")


def test_require_marks_the_dependency() -> None:
    """The returned dependency carries the permission marker used by the coverage test."""
    assert getattr(require("job.view"), "__openflow_permission__") == "job.view"  # noqa: B009


def test_jobs_permissions_registered() -> None:
    """jobs.view and jobs.retry exist in the Operations area; retry requires view."""
    assert REGISTRY["jobs.view"].area == "Operations"
    assert REGISTRY["jobs.retry"].area == "Operations"
    assert REGISTRY["jobs.retry"].depends_on == ("jobs.view",)
    assert REGISTRY["jobs.view"].depends_on == ()
