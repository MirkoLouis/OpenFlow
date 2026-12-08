"""Move service: version, transition, permission/scope/stage role, gate, override, concurrency."""

import asyncio
from dataclasses import replace
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from openflow.core.authz import load_principal
from openflow.core.db import session_factory_for, set_org_context
from openflow.core.errors import AppError
from openflow.repositories import applications as applications_repository
from openflow.schemas.moves import MoveResult
from openflow.services import applications as applications_service
from openflow.services import moves as moves_service
from openflow.services import pipelines
from tests.conftest import (
    LoginAs,
    OrgUsers,
    SeededJobs,
    seed_application,
    seed_submission,
    set_grant_scope,
)

QUALIFIED_CRITERIA = {
    key: {"status": "QUALIFIED", "reason": ""}
    for key in ("education", "training", "experience", "eligibility")
}


def error_code(response: httpx.Response) -> str:
    """The error envelope's code."""
    return response.json()["error"]["code"]


async def move(
    client: httpx.AsyncClient,
    application_id: UUID,
    to_stage: str,
    *,
    version: int = 1,
    **extra: Any,
) -> httpx.Response:
    """POST a move request."""
    return await client.post(
        f"/api/applications/{application_id}/moves",
        json={"to_stage": to_stage, "expected_version": version, **extra},
    )


async def stage_and_version(
    owner_engine: AsyncEngine, org_id: UUID, application_id: UUID
) -> tuple[str, int]:
    """Read the stored stage and version of an application."""
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org_id)}
        )
        row = (
            await connection.execute(
                text("SELECT current_stage_key, version FROM applications WHERE id = :a"),
                {"a": application_id},
            )
        ).one()
    return row.current_stage_key, row.version


async def test_move_forward_with_passing_gate(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    org_users: OrgUsers,
    owner_engine: AsyncEngine,
) -> None:
    """A passing gate lets the move through: version 2, transition and audit rows written."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "initial_eval")
    await seed_submission(
        owner_engine,
        jobs_a,
        org_users,
        application_id,
        form_key="deped_qs_eval",
        stage="initial_eval",
        data={"criteria": QUALIFIED_CRITERIA},
    )
    client = await login_as("hr_admin")
    response = await move(client, application_id, "assessment")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "application_id": str(application_id),
        "from_stage": "initial_eval",
        "to_stage": "assessment",
        "version": 2,
        "gate_overridden": False,
    }
    assert await stage_and_version(owner_engine, jobs_a.org_id, application_id) == (
        "assessment",
        2,
    )
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(jobs_a.org_id)}
        )
        transitions = (
            await connection.execute(
                text(
                    "SELECT from_stage, to_stage, gate_overridden FROM stage_transitions "
                    "WHERE application_id = :a ORDER BY at, to_stage"
                ),
                {"a": application_id},
            )
        ).all()
        audited = (
            await connection.execute(
                text("SELECT data FROM audit_log WHERE action = 'application.move'")
            )
        ).scalar_one()
    assert {(t.from_stage, t.to_stage) for t in transitions} == {
        (None, "applied"),
        ("initial_eval", "assessment"),
    }
    assert audited == {
        "from_stage": "initial_eval",
        "to_stage": "assessment",
        "gate_overridden": False,
        "reason": None,
        "job_ids": [],
    }


async def test_disallowed_transition_422(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A target outside the stage's transitions is 422 transition_not_allowed."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    client = await login_as("hr_admin")
    response = await move(client, application_id, "ranking")
    assert (response.status_code, error_code(response)) == (422, "move.transition_not_allowed")


async def test_gate_failed_422_with_reasons(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """No submissions: the gate fails and the reasons are listed."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "initial_eval")
    client = await login_as("hr_admin")
    response = await move(client, application_id, "assessment")
    assert (response.status_code, error_code(response)) == (422, "move.gate_failed")
    assert response.json()["error"]["details"]["reasons"] == [
        "No submissions for form 'deped_qs_eval'"
    ]
    # Nothing changed.
    assert await stage_and_version(owner_engine, jobs_a.org_id, application_id) == (
        "initial_eval",
        1,
    )


async def test_backward_move_skips_gate(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """Waitlist to ranking is not a forward move, so no gate is evaluated."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "waitlist")
    client = await login_as("recruiter")
    response = await move(client, application_id, "ranking")
    assert response.status_code == 200, response.text
    assert response.json()["gate_overridden"] is False


async def test_reject_needs_reason_and_permission(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """Reject needs application.reject (403) and a non-blank reason (422)."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    evaluator = await login_as("evaluator")
    denied = await move(evaluator, application_id, "not_selected", reason="No")
    assert (denied.status_code, error_code(denied)) == (403, "authz.missing_permission")
    recruiter = await login_as("recruiter")
    blank = await move(recruiter, application_id, "not_selected", reason="   ")
    assert (blank.status_code, error_code(blank)) == (422, "move.reason_required")
    accepted = await move(recruiter, application_id, "not_selected", reason="Not qualified")
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["to_stage"] == "not_selected"


async def test_withdraw_reason_optional(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """Withdrawing on behalf needs no reason and ignores the stage roles."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "initial_eval")
    client = await login_as("recruiter")
    response = await move(client, application_id, "withdrawn")
    assert response.status_code == 200, response.text


async def test_stage_role_not_allowed_403(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A recruiter holds application.move but not a role listed on initial_eval."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "initial_eval")
    client = await login_as("recruiter")
    response = await move(client, application_id, "assessment")
    assert (response.status_code, error_code(response)) == (403, "authz.stage_role_not_allowed")


async def test_out_of_scope_403(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A hiring manager (assigned scope) may not move an application of a job they are not on."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied", tech=True)
    client = await login_as("hiring_manager")
    response = await move(client, application_id, "app_review")
    assert (response.status_code, error_code(response)) == (403, "authz.out_of_scope")


async def test_other_org_application_404(
    login_as: LoginAs, jobs_a: SeededJobs, jobs_b: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """RLS hides another org's application: 404 not_found."""
    application_id, _ = await seed_application(owner_engine, jobs_b, "applied")
    client = await login_as("hr_admin")
    response = await move(client, application_id, "initial_eval")
    assert (response.status_code, error_code(response)) == (404, "resource.not_found")


async def test_view_scope_checked_before_version(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """An evaluator off the Tech job's team gets out_of_scope, not a version or stage leak."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied", tech=True)
    client = await login_as("evaluator")
    response = await move(client, application_id, "app_review", version=99)
    assert (response.status_code, error_code(response)) == (403, "authz.out_of_scope")


async def test_out_of_scope_mover_does_not_lock_the_application(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A rejected out-of-scope move returns while another transaction holds the row lock."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied", tech=True)
    client = await login_as("evaluator")
    async with owner_engine.connect() as connection, connection.begin():
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(jobs_a.org_id)}
        )
        await connection.execute(
            text("SELECT id FROM applications WHERE id = :a FOR UPDATE"), {"a": application_id}
        )
        request = asyncio.create_task(move(client, application_id, "app_review"))
        done, _ = await asyncio.wait({request}, timeout=3)
        # It must finish (403) without waiting for the lock held above.
        assert done, "the out-of-scope request blocked on the row lock"
    assert (request.result().status_code, error_code(request.result())) == (
        403,
        "authz.out_of_scope",
    )


async def test_stale_version_409(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A wrong expected_version is 409 version_conflict and changes nothing."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "waitlist")
    client = await login_as("recruiter")
    response = await move(client, application_id, "ranking", version=7)
    assert (response.status_code, error_code(response)) == (409, "move.version_conflict")
    assert await stage_and_version(owner_engine, jobs_a.org_id, application_id) == ("waitlist", 1)


async def test_override_gate_requires_permission_and_reason(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """On a failing gate the override needs application.override_gate and a reason."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "assessment")
    recruiter = await login_as("recruiter")
    denied = await move(recruiter, application_id, "ranking", override_gate=True, reason="Ok")
    assert (denied.status_code, error_code(denied)) == (403, "authz.missing_permission")
    hr_admin = await login_as("hr_admin")
    blank = await move(hr_admin, application_id, "ranking", override_gate=True, reason=" ")
    assert (blank.status_code, error_code(blank)) == (422, "move.override_reason_required")
    missing = await move(hr_admin, application_id, "ranking", override_gate=True)
    assert (missing.status_code, error_code(missing)) == (422, "move.override_reason_required")


async def test_override_gate_recorded(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """An overridden failing gate records gate_overridden and the reason in transition and audit."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "assessment")
    client = await login_as("hr_admin")
    response = await move(
        client, application_id, "ranking", override_gate=True, reason="Panel waived it"
    )
    assert response.status_code == 200, response.text
    assert response.json()["gate_overridden"] is True
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(jobs_a.org_id)}
        )
        overridden = (
            await connection.execute(
                text(
                    "SELECT gate_overridden, reason FROM stage_transitions "
                    "WHERE application_id = :a AND to_stage = 'ranking'"
                ),
                {"a": application_id},
            )
        ).one()
        audited = (
            await connection.execute(
                text("SELECT data FROM audit_log WHERE action = 'application.move'")
            )
        ).scalar_one()
    assert (overridden.gate_overridden, overridden.reason) == (True, "Panel waived it")
    assert audited["gate_overridden"] is True
    assert audited["reason"] == "Panel waived it"


async def test_override_flag_ignored_when_gate_passes(
    login_as: LoginAs, jobs_a: SeededJobs, org_users: OrgUsers, owner_engine: AsyncEngine
) -> None:
    """A passing gate needs no override permission and records gate_overridden=false."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "assessment")
    await seed_submission(
        owner_engine,
        jobs_a,
        org_users,
        application_id,
        form_key="deped_assessment",
        stage="assessment",
        data={"education": 80},
    )
    client = await login_as("recruiter")
    response = await move(client, application_id, "ranking", override_gate=True)
    assert response.status_code == 200, response.text
    assert response.json()["gate_overridden"] is False


async def test_move_from_terminal_rejected(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A hired application has no transitions: 422 transition_not_allowed."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "hired")
    client = await login_as("hr_admin")
    response = await move(client, application_id, "ranking")
    assert (response.status_code, error_code(response)) == (422, "move.transition_not_allowed")


async def test_allowed_moves_for_filters_and_flags_gate(
    login_as: LoginAs,
    jobs_a: SeededJobs,
    org_users: OrgUsers,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
) -> None:
    """The hint lists permitted targets with gate_ok (forward only) and requires_reason."""
    application_id, version_id = await seed_application(owner_engine, jobs_a, "initial_eval")
    async with session_factory_for(app_engine)() as session, session.begin():
        await set_org_context(session, jobs_a.org_id)
        loaded = await pipelines.get_version(session, version_id)
        application = await applications_repository.get_application_for_update(
            session, application_id
        )
        assert application is not None
        hr_admin = await load_principal(
            session, org_users[("a", "hr_admin")].user_id, jobs_a.org_id
        )
        recruiter = await load_principal(
            session, org_users[("a", "recruiter")].user_id, jobs_a.org_id
        )
        evaluator = await load_principal(
            session, org_users[("a", "evaluator")].user_id, jobs_a.org_id
        )
    hints = applications_service.allowed_moves_for(hr_admin, loaded, application, {})
    assert [(m.to_stage, m.requires_reason, m.gate_ok) for m in hints] == [
        ("assessment", False, False),
        ("not_selected", True, None),
        ("withdrawn", False, None),
    ]
    assert hints[0].name == "Assessment"
    # Passing submissions flip gate_ok.
    passing = {"deped_qs_eval": [{"criteria": QUALIFIED_CRITERIA}]}
    flipped = applications_service.allowed_moves_for(hr_admin, loaded, application, passing)
    assert flipped[0].gate_ok is True
    # A recruiter fails the stage role check for forward and reject moves, keeps withdraw.
    assert [
        m.to_stage
        for m in applications_service.allowed_moves_for(recruiter, loaded, application, {})
    ] == ["withdrawn"]
    # An evaluator holds no move permission at all.
    assert applications_service.allowed_moves_for(evaluator, loaded, application, {}) == []


@pytest.mark.parametrize("source", ["not_selected", "withdrawn"])
async def test_move_from_rejected_or_withdrawn_is_not_allowed(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine, source: str
) -> None:
    """Terminal system stages other than hired also have no way out."""
    application_id, _ = await seed_application(owner_engine, jobs_a, source)
    client = await login_as("hr_admin")
    for target in ("applied", "initial_eval", "hired"):
        response = await move(client, application_id, target)
        assert (response.status_code, error_code(response)) == (422, "move.transition_not_allowed")


async def test_move_to_hired_evaluates_the_gate_of_the_gated_stage(
    jobs_a: SeededJobs,
    org_users: OrgUsers,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A forward move into hired runs the source stage's gate (no seed gates a hired move)."""
    application_id, version_id = await seed_application(owner_engine, jobs_a, "appointment")
    factory = session_factory_for(app_engine)
    async with factory() as session, session.begin():
        await set_org_context(session, jobs_a.org_id)
        loaded = await pipelines.get_version(session, version_id)
        gate = moves_service.current_gate(loaded.definition, "assessment")
        assert gate is not None
        # Same pipeline, but the stage before hired now carries a gate nobody has satisfied.
        gated_stages = [
            stage.model_copy(update={"gate": gate}) if stage.key == "appointment" else stage
            for stage in loaded.definition.stages
        ]
        gated = replace(
            loaded, definition=loaded.definition.model_copy(update={"stages": gated_stages})
        )

        async def serve_gated_version(_session: object, _version_id: UUID) -> Any:
            """Stand in for get_version with the modified definition."""
            return gated

        monkeypatch.setattr(pipelines, "get_version", serve_gated_version)
        principal = await load_principal(
            session, org_users[("a", "hr_admin")].user_id, jobs_a.org_id
        )
        with pytest.raises(AppError) as raised:
            await moves_service.move_application(
                session,
                principal,
                application_id=application_id,
                to_stage="hired",
                expected_version=1,
                reason=None,
            )
    assert raised.value.code == "move.gate_failed"
    assert await stage_and_version(owner_engine, jobs_a.org_id, application_id) == (
        "appointment",
        1,
    )


# --- check order with several simultaneous failures (first failing check wins) ---


async def test_order_stale_version_before_disallowed_transition(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """Stale version and a disallowed target together: 409 version_conflict."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    client = await login_as("hr_admin")
    response = await move(client, application_id, "ranking", version=9)
    assert (response.status_code, error_code(response)) == (409, "move.version_conflict")


async def test_order_disallowed_transition_before_missing_permission(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A viewer (no application.move) asking for a disallowed target gets the 422 first."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    client = await login_as("viewer")
    response = await move(client, application_id, "ranking")
    assert (response.status_code, error_code(response)) == (422, "move.transition_not_allowed")


async def test_order_missing_permission_before_stage_role(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A viewer lacks the permission and the stage role: missing_permission wins."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "initial_eval")
    client = await login_as("viewer")
    response = await move(client, application_id, "assessment")
    assert (response.status_code, error_code(response)) == (403, "authz.missing_permission")


async def test_order_target_scope_before_stage_role(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """Out of the move permission's scope and without the stage role: out_of_scope wins."""
    await set_grant_scope(owner_engine, jobs_a.org_id, "recruiter", "application.move", "assigned")
    application_id, _ = await seed_application(owner_engine, jobs_a, "interview_loop", tech=True)
    client = await login_as("recruiter")
    response = await move(client, application_id, "debrief")
    assert (response.status_code, error_code(response)) == (403, "authz.out_of_scope")


async def test_order_gate_failure_before_override_permission(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """Without override_gate a failing gate is gate_failed, even for a caller lacking override."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "assessment")
    client = await login_as("recruiter")
    response = await move(client, application_id, "ranking")
    assert (response.status_code, error_code(response)) == (422, "move.gate_failed")


async def test_order_reject_permission_before_reason(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """An evaluator rejecting with a blank reason gets missing_permission, not reason_required."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "applied")
    client = await login_as("evaluator")
    response = await move(client, application_id, "not_selected", reason="  ")
    assert (response.status_code, error_code(response)) == (403, "authz.missing_permission")


async def test_order_stage_role_before_reject_reason(
    login_as: LoginAs, jobs_a: SeededJobs, owner_engine: AsyncEngine
) -> None:
    """A recruiter off the stage's roles rejecting without a reason: stage_role_not_allowed."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "initial_eval")
    client = await login_as("recruiter")
    response = await move(client, application_id, "not_selected")
    assert (response.status_code, error_code(response)) == (403, "authz.stage_role_not_allowed")


async def test_concurrent_moves_one_wins(
    jobs_a: SeededJobs,
    org_users: OrgUsers,
    owner_engine: AsyncEngine,
    app_engine: AsyncEngine,
) -> None:
    """Two sessions race on the same version: the second waits on FOR UPDATE, then conflicts."""
    application_id, _ = await seed_application(owner_engine, jobs_a, "waitlist")
    factory = session_factory_for(app_engine)
    user_id = org_users[("a", "recruiter")].user_id

    async def wait_until_a_lock_is_awaited() -> None:
        """Poll pg_locks until a backend of this test database waits for a lock."""
        async with owner_engine.connect() as connection:
            for _ in range(200):
                # Scoped to this database, so another database's waiters are never counted.
                waiting = (
                    await connection.execute(
                        text(
                            "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a "
                            "ON a.pid = l.pid WHERE NOT l.granted "
                            "AND a.datname = current_database()"
                        )
                    )
                ).scalar_one()
                if waiting:
                    return
                await asyncio.sleep(0.05)
        raise AssertionError("the second mover never blocked on the row lock")

    first_holds_lock = asyncio.Event()

    async def attempt(hold_until_contended: bool) -> MoveResult:
        """Run one move in its own session and transaction (own connection, app role)."""
        async with factory() as session, session.begin():
            principal = await load_principal(session, user_id, jobs_a.org_id)
            result = await moves_service.move_application(
                session,
                principal,
                application_id=application_id,
                to_stage="ranking",
                expected_version=1,
                reason=None,
            )
            # Keep the lock until the other session is provably waiting for it.
            if hold_until_contended:
                first_holds_lock.set()
                await wait_until_a_lock_is_awaited()
            return result

    first = asyncio.create_task(attempt(True))
    # The second session starts only once the first holds the row lock.
    await first_holds_lock.wait()
    second = asyncio.create_task(attempt(False))
    results = await asyncio.gather(first, second, return_exceptions=True)
    assert isinstance(results[0], MoveResult)
    # The second session lost the race on the row version.
    assert isinstance(results[1], AppError) and results[1].code == "move.version_conflict"
    assert await transition_count(owner_engine, jobs_a.org_id, application_id) == 2


async def transition_count(owner_engine: AsyncEngine, org_id: UUID, application_id: UUID) -> int:
    """Number of stage_transitions rows of the application."""
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org_id)}
        )
        return (
            await connection.execute(
                text("SELECT count(*) FROM stage_transitions WHERE application_id = :a"),
                {"a": application_id},
            )
        ).scalar_one()
