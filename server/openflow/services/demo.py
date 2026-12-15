"""Demo seeding: two orgs filled through the real services, so transitions and audit are real."""

import secrets
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import error_catalog
from openflow.core.authz import Principal, load_principal
from openflow.core.errors import AppError
from openflow.core.security import hash_password
from openflow.engine.seeds import SeedPipeline
from openflow.repositories import pipelines as pipelines_repository
from openflow.repositories import roles as roles_repository
from openflow.repositories import users as users_repository
from openflow.schemas.applications import ApplicationCreate
from openflow.schemas.candidates import CandidateCreate
from openflow.schemas.jobs import JobCreate, JobUpdate
from openflow.schemas.submissions import SubmissionCreate
from openflow.services import applications, candidates, jobs, moves, recipients, submissions
from openflow.services.demo_data import (
    DEMO_ORG_SLUGS,
    DEMO_PIPELINES,
    DEMO_USERS,
    JOB_ADMIN_ROLE,
    RECRUITER_ROLE,
    TEAM_ROLES_BY_SEED,
    DemoCandidate,
    DemoPipeline,
)
from openflow.services.orgs import create_org, require_password_length
from openflow.services.pipelines import load_valid_seeds
from openflow.services.roles import PRESET_ROLES

OWNER_ROLE = "owner"
START_STAGE = "applied"
REJECT_STAGE = "not_selected"
HIRED_STAGE = "hired"
# create_org conflicts that mean "the demo data is already there".
DEMO_CONFLICT_CODES = frozenset(
    {error_catalog.ORG_SLUG_TAKEN.code, error_catalog.ORG_EMAIL_TAKEN.code}
)


@dataclass(frozen=True)
class DemoSummary:
    """What the command prints: the org slugs and the emails of the created users."""

    password: str
    emails: list[str]


def new_demo_password() -> str:
    """A random URL-safe password, shown once by the command."""
    return secrets.token_urlsafe(12)


def demo_email(login: str, slug: str) -> str:
    """The email of a demo login in an org, e.g. recruiter@demo-a.test."""
    return f"{login}@{slug}.test"


async def create_demo_users(
    session: AsyncSession, org_id: UUID, owner_id: UUID, slug: str, password: str
) -> dict[str, UUID]:
    """Create the demo users (the owner already exists); returns login -> user id."""
    password_hash = hash_password(password)
    role_ids = {
        row.key: row.id for row in await roles_repository.list_roles(session, org_id=org_id)
    }
    users = {OWNER_ROLE: owner_id}
    # Every other demo user holds exactly one role.
    for demo_user in DEMO_USERS:
        if demo_user.login == OWNER_ROLE:
            continue
        user_id = await users_repository.insert_user(
            session,
            org_id=org_id,
            email=demo_email(demo_user.login, slug),
            display_name=demo_user.display_name or PRESET_ROLES[demo_user.role_key].name,
            password_hash=password_hash,
        )
        await roles_repository.assign_role(
            session, org_id=org_id, user_id=user_id, role_id=role_ids[demo_user.role_key]
        )
        users[demo_user.login] = user_id
    recipients.invalidate(org_id)
    return users


async def load_principals(
    session: AsyncSession, org_id: UUID, users: dict[str, UUID]
) -> dict[str, Principal]:
    """Principals built from the real users' stored grants, exactly as authentication does."""
    return {
        login: await load_principal(session, user_id, org_id) for login, user_id in users.items()
    }


async def open_job(
    session: AsyncSession,
    principals: dict[str, Principal],
    seed: SeedPipeline,
    version_id: UUID,
    users: dict[str, UUID],
) -> UUID:
    """Create the seed's job, open it and set its hiring team."""
    admin = principals[JOB_ADMIN_ROLE]
    job = await jobs.create_job(
        session, admin, JobCreate(title=seed.name, pipeline_version_id=version_id)
    )
    await jobs.update_job(session, admin, job.id, JobUpdate(status="open"))
    team = [users[role] for role in TEAM_ROLES_BY_SEED[seed.slug]]
    await jobs.replace_team(session, admin, job.id, team)
    return job.id


async def submit_forms(
    session: AsyncSession,
    principals: dict[str, Principal],
    application_id: UUID,
    stage: str,
    pipeline: DemoPipeline,
) -> None:
    """File the forms the stage's step lists, each as a principal holding the named role."""
    # One submission per (role, answers) pair.
    for role, answers in pipeline.steps[stage].submissions:
        await submissions.submit(
            session,
            principals[role],
            application_id,
            SubmissionCreate(stage_key=stage, data=answers),
        )


async def advance_to(
    session: AsyncSession,
    principals: dict[str, Principal],
    pipeline: DemoPipeline,
    application_id: UUID,
    target: str,
) -> int:
    """Walk the recipe from `applied` until the application sits in the target stage."""
    stage = START_STAGE
    version = 1
    # Each pass completes the current stage and moves on.
    while stage != target:
        step = pipeline.steps[stage]
        await submit_forms(session, principals, application_id, stage, pipeline)
        result = await moves.move_application(
            session,
            principals[step.mover_role],
            application_id=application_id,
            to_stage=step.next_stage,
            expected_version=version,
            reason=None,
        )
        stage, version = result.to_stage, result.version
    return version


async def seed_candidate(
    session: AsyncSession,
    principals: dict[str, Principal],
    pipeline: DemoPipeline,
    job_id: UUID,
    demo: DemoCandidate,
) -> None:
    """Create the candidate and application, then drive it to its resting stage."""
    recruiter = principals[RECRUITER_ROLE]
    candidate = await candidates.create_candidate(
        session, recruiter, CandidateCreate(full_name=demo.full_name, email=demo.email)
    )
    application = await applications.create_application(
        session, recruiter, ApplicationCreate(job_id=job_id, candidate_id=candidate.id)
    )
    # A rejection walks to the stage it happens in; otherwise to the resting stage.
    target = demo.rejected_from if demo.stage == REJECT_STAGE and demo.rejected_from else demo.stage
    version = await advance_to(session, principals, pipeline, application.id, target)
    if demo.stage != REJECT_STAGE:
        return
    await moves.move_application(
        session,
        principals[pipeline.reject_role],
        application_id=application.id,
        to_stage=REJECT_STAGE,
        expected_version=version,
        reason=demo.reason,
    )


async def seed_demo_org(session: AsyncSession, slug: str, password: str) -> list[str]:
    """Create one demo org with users, one open job per seed and the demo candidates."""
    owner_email = demo_email(OWNER_ROLE, slug)
    created = await create_org(
        session,
        name=f"Demo {slug[-1].upper()}",
        slug=slug,
        owner_email=owner_email,
        owner_password=password,
        owner_display_name=PRESET_ROLES[OWNER_ROLE].name,
    )
    users = await create_demo_users(session, created.org_id, created.owner_user_id, slug, password)
    principals = await load_principals(session, created.org_id, users)
    version_ids = await pipelines_repository.list_builtin_version_ids(session)
    # One job, with its candidates, per seed pipeline.
    for seed in load_valid_seeds(set(PRESET_ROLES)):
        job_id = await open_job(session, principals, seed, version_ids[seed.name], users)
        pipeline = DEMO_PIPELINES[seed.slug]
        for demo in pipeline.candidates:
            await seed_candidate(session, principals, pipeline, job_id, demo)
    return [demo_email(demo_user.login, slug) for demo_user in DEMO_USERS]


async def seed_demo(session: AsyncSession, password: str | None = None) -> DemoSummary:
    """Seed every demo org in the caller's transaction; an existing demo aborts with demo.exists.

    The password is used as given (None generates a random one); a short one is rejected
    before anything is written.
    """
    if password is None:
        password = new_demo_password()
    require_password_length(password)
    emails: list[str] = []
    # Both orgs share one password and one transaction, so a clash leaves nothing behind.
    for slug in DEMO_ORG_SLUGS:
        try:
            emails.extend(await seed_demo_org(session, slug, password))
        except AppError as error:
            # Both a taken slug and a taken demo email mean the demo data is already there.
            if error.code not in DEMO_CONFLICT_CODES:
                raise
            raise AppError(
                error_catalog.DEMO_EXISTS,
                f"Demo organization {slug} already exists or its users' email addresses are "
                "taken; seed-demo only runs once",
            ) from error
    return DemoSummary(password=password, emails=emails)
