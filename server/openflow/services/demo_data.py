"""Declarative definition of the demo data: orgs, roles, candidates and form answers."""

from dataclasses import dataclass, field
from typing import Any

DEMO_ORG_SLUGS = ("demo-a", "demo-b")
DEPED_SLUG = "deped_teacher_1"
TECH_SLUG = "tech_software_engineer"
# Who sits on each seed's job team. The Tech evaluator is the recipient of its notify_role action.
TEAM_ROLES_BY_SEED = {DEPED_SLUG: ("evaluator", "hiring_manager"), TECH_SLUG: ("evaluator",)}
# Role that creates jobs and candidates and applies candidates.
RECRUITER_ROLE = "recruiter"
JOB_ADMIN_ROLE = "hr_admin"

DEPED_QUALIFIED = {
    "criteria": {
        key: {"status": "QUALIFIED", "reason": ""}
        for key in ("education", "training", "experience", "eligibility")
    }
}
DEPED_ASSESSMENT = {
    key: 4
    for key in (
        "education",
        "training",
        "experience",
        "performance",
        "demo_teaching",
        "interview",
        "potential",
    )
}


@dataclass(frozen=True)
class DemoUser:
    """A demo login (the part before the @) and the single preset role it holds."""

    login: str
    role_key: str
    # None shows the role's own name.
    display_name: str | None = None


# The first user of a role is named after it. The second evaluator is on no team, so it shows that
# notifications skip role holders who are out of scope.
DEMO_USERS = (
    DemoUser("owner", "owner"),
    DemoUser("hr_admin", "hr_admin"),
    DemoUser("recruiter", "recruiter"),
    DemoUser("hiring_manager", "hiring_manager"),
    DemoUser("evaluator", "evaluator"),
    DemoUser("viewer", "viewer"),
    DemoUser("evaluator2", "evaluator", "Evaluator 2"),
)


@dataclass(frozen=True)
class StageStep:
    """How an application leaves a stage: the forms to submit first, then who moves it on."""

    next_stage: str
    mover_role: str
    # (submitter role, answers) pairs filed before the move.
    submissions: tuple[tuple[str, dict[str, Any]], ...] = ()


@dataclass(frozen=True)
class DemoCandidate:
    """A demo candidate and where the application should end up.

    `stage` is the stage the application rests in (`hired` and `not_selected` included).
    A not_selected candidate is rejected from `rejected_from` with `reason`.
    """

    full_name: str
    email: str
    stage: str
    rejected_from: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class DemoPipeline:
    """Recipe for one seed: its steps by stage, who rejects, and the demo candidates."""

    steps: dict[str, StageStep]
    reject_role: str
    candidates: tuple[DemoCandidate, ...] = field(default_factory=tuple)


# Each candidate rests at a different stage so the board shows every column that matters.
DEPED_PIPELINE = DemoPipeline(
    steps={
        "applied": StageStep("initial_eval", "recruiter"),
        "initial_eval": StageStep("assessment", "hr_admin", (("evaluator", DEPED_QUALIFIED),)),
        "assessment": StageStep("ranking", "hiring_manager", (("evaluator", DEPED_ASSESSMENT),)),
        "ranking": StageStep("appointment", "hiring_manager", (("evaluator", {"rank": 1}),)),
        "appointment": StageStep("hired", "hiring_manager"),
    },
    reject_role="hr_admin",
    candidates=(
        DemoCandidate("Maria Santos", "maria.santos@example.test", "applied"),
        DemoCandidate("Jose Reyes", "jose.reyes@example.test", "initial_eval"),
        DemoCandidate("Ana Cruz", "ana.cruz@example.test", "assessment"),
        DemoCandidate("Luis Garcia", "luis.garcia@example.test", "ranking"),
        DemoCandidate("Carla Bautista", "carla.bautista@example.test", "hired"),
        DemoCandidate(
            "Mark Villanueva",
            "mark.villanueva@example.test",
            "not_selected",
            rejected_from="initial_eval",
            reason="Does not meet the qualification standards",
        ),
    ),
)

# The all-scope hr_admin files the screening forms. Leaving the interview loop needs two
# scorecards and the team has one evaluator, so the demo stops there.
TECH_PIPELINE = DemoPipeline(
    steps={
        "applied": StageStep("app_review", "recruiter"),
        "app_review": StageStep(
            "recruiter_screen",
            "recruiter",
            (("hr_admin", {"decision": {"status": "QUALIFIED"}}),),
        ),
        "recruiter_screen": StageStep(
            "tech_screen",
            "recruiter",
            (("hr_admin", {"communication": 4, "motivation": 4}),),
        ),
        "tech_screen": StageStep(
            "interview_loop",
            "recruiter",
            (("hr_admin", {"problem_solving": 4, "code_quality": 4}),),
        ),
    },
    reject_role="recruiter",
    candidates=(
        DemoCandidate("Priya Nair", "priya.nair@example.test", "applied"),
        DemoCandidate("Tomas Berg", "tomas.berg@example.test", "app_review"),
        DemoCandidate("Lena Fischer", "lena.fischer@example.test", "recruiter_screen"),
        DemoCandidate("Omar Haddad", "omar.haddad@example.test", "tech_screen"),
        DemoCandidate("Yuki Tanaka", "yuki.tanaka@example.test", "interview_loop"),
        DemoCandidate(
            "Sam Okafor",
            "sam.okafor@example.test",
            "not_selected",
            rejected_from="tech_screen",
            reason="Code quality below the bar",
        ),
    ),
)

DEMO_PIPELINES = {DEPED_SLUG: DEPED_PIPELINE, TECH_SLUG: TECH_PIPELINE}
