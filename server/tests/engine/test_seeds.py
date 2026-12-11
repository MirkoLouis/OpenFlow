"""Seed pipelines: both load, validate against the engine, and gate realistically."""

import json
import shutil
from pathlib import Path

import pytest
from docx import Document

from openflow.engine.forms import validate_submission
from openflow.engine.gates import evaluate_gate
from openflow.engine.seeds import DEFAULT_SEEDS_DIR, SeedError, SeedPipeline, load_seed_pipelines
from openflow.services.roles import PRESET_ROLES


def seed_by_slug(slug: str) -> SeedPipeline:
    """Load the real seeds and pick one by slug."""
    return next(seed for seed in load_seed_pipelines() if seed.slug == slug)


def stage_gate(seed: SeedPipeline, key: str):
    """Return the gate of one stage of a seed."""
    return next(stage.gate for stage in seed.definition.stages if stage.key == key)


def test_both_seeds_load_and_validate():
    seeds = load_seed_pipelines()
    assert {seed.slug for seed in seeds} == {"deped_teacher_1", "tech_software_engineer"}


def test_seed_roles_are_preset_keys():
    for seed in load_seed_pipelines():
        for stage in seed.definition.stages:
            assert set(stage.allowed_roles) <= set(PRESET_ROLES)


def test_deped_gate_blocks_one_disqualified_criterion():
    gate = stage_gate(seed_by_slug("deped_teacher_1"), "initial_eval")
    qualified = {"status": "QUALIFIED"}
    passing = {
        "criteria": {c: qualified for c in ("education", "training", "experience", "eligibility")}
    }
    assert evaluate_gate(gate, {"deped_qs_eval": [passing]}).passed
    failing = {
        "criteria": {
            **passing["criteria"],
            "training": {"status": "DISQUALIFIED", "reason": "No certificate"},
        }
    }
    assert not evaluate_gate(gate, {"deped_qs_eval": [failing]}).passed


def test_tech_interview_gate_needs_two_interviewers():
    gate = stage_gate(seed_by_slug("tech_software_engineer"), "interview_loop")
    one = {"interview_scorecard": [{"score": 5}]}
    two = {"interview_scorecard": [{"score": 4}, {"score": 4}]}
    low = {"interview_scorecard": [{"score": 3}, {"score": 3}]}
    assert not evaluate_gate(gate, one).passed
    assert evaluate_gate(gate, two).passed
    assert not evaluate_gate(gate, low).passed


def test_default_dir_is_inside_package():
    assert DEFAULT_SEEDS_DIR.is_dir()
    assert DEFAULT_SEEDS_DIR.parent.name == "openflow"


def test_broken_seed_reports_all_problems(tmp_path: Path):
    seeds_dir = tmp_path / "seeds"
    shutil.copytree(DEFAULT_SEEDS_DIR, seeds_dir)
    # Break one stage's role and one form's key (mismatching its file stem)
    pipeline_path = seeds_dir / "deped_teacher_1" / "pipeline.json"
    pipeline = json.loads(pipeline_path.read_text())
    pipeline["definition"]["stages"][0]["allowed_roles"] = ["no_such_role"]
    pipeline_path.write_text(json.dumps(pipeline))
    form_path = seeds_dir / "tech_software_engineer" / "forms" / "debrief.json"
    form = json.loads(form_path.read_text())
    form["key"] = "other"
    form_path.write_text(json.dumps(form))
    with pytest.raises(SeedError) as caught:
        load_seed_pipelines(seeds_dir)
    joined = "\n".join(caught.value.problems)
    assert "deped_teacher_1" in joined and "no_such_role" in joined
    assert "tech_software_engineer" in joined and "debrief" in joined


def copy_seeds(tmp_path: Path) -> Path:
    """Copy the real seeds into a scratch directory the test may break."""
    seeds_dir = tmp_path / "seeds"
    shutil.copytree(DEFAULT_SEEDS_DIR, seeds_dir)
    return seeds_dir


def problems_of(seeds_dir: Path) -> str:
    """Load the seeds, expect a SeedError and return its problems joined."""
    with pytest.raises(SeedError) as caught:
        load_seed_pipelines(seeds_dir)
    return "\n".join(caught.value.problems)


def test_unreadable_form_is_a_problem_not_an_exception(tmp_path: Path):
    seeds_dir = copy_seeds(tmp_path)
    # A directory named like a form file raises IsADirectoryError (an OSError) on read
    (seeds_dir / "deped_teacher_1" / "forms" / "broken.json").mkdir()
    assert "form file broken.json" in problems_of(seeds_dir)


def test_missing_seeds_dir_raises_seed_error(tmp_path: Path):
    assert "not found" in problems_of(tmp_path / "nope")


def test_empty_seeds_dir_raises_seed_error(tmp_path: Path):
    assert "no seed pipelines found" in problems_of(tmp_path)


def test_symlinked_pipeline_outside_seeds_dir_is_rejected(tmp_path: Path):
    seeds_dir = copy_seeds(tmp_path)
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    pipeline_path = seeds_dir / "deped_teacher_1" / "pipeline.json"
    pipeline_path.unlink()
    pipeline_path.symlink_to(outside)
    assert "pipeline.json resolves outside the seeds directory" in problems_of(seeds_dir)


def test_symlinked_form_outside_seeds_dir_is_rejected(tmp_path: Path):
    seeds_dir = copy_seeds(tmp_path)
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    form_path = seeds_dir / "tech_software_engineer" / "forms" / "debrief.json"
    form_path.unlink()
    form_path.symlink_to(outside)
    assert "debrief.json resolves outside the seeds directory" in problems_of(seeds_dir)


def test_slug_must_match_directory_name(tmp_path: Path):
    seeds_dir = copy_seeds(tmp_path)
    pipeline_path = seeds_dir / "deped_teacher_1" / "pipeline.json"
    pipeline = json.loads(pipeline_path.read_text())
    pipeline["slug"] = "renamed"
    pipeline_path.write_text(json.dumps(pipeline))
    assert "slug 'renamed' differs from the directory name" in problems_of(seeds_dir)


QUALIFIED = {"status": "QUALIFIED"}
CRITERIA = ("education", "training", "experience", "eligibility")
ASSESSMENT = dict.fromkeys(
    (
        "education",
        "training",
        "experience",
        "performance",
        "demo_teaching",
        "interview",
        "potential",
    ),
    4,
)

# (seed, gated stage, passing submissions, failing submissions), all for the stage's own form
GATED_STAGE_CASES = [
    (
        "deped_teacher_1",
        "initial_eval",
        [{"criteria": dict.fromkeys(CRITERIA, QUALIFIED)}],
        [
            {
                "criteria": {
                    **dict.fromkeys(CRITERIA, QUALIFIED),
                    "eligibility": {"status": "DISQUALIFIED", "reason": "No LET result"},
                }
            }
        ],
    ),
    ("deped_teacher_1", "assessment", [ASSESSMENT], []),
    (
        "tech_software_engineer",
        "app_review",
        [{"decision": QUALIFIED}],
        [{"decision": {"status": "DISQUALIFIED", "reason": "Missing work authorisation"}}],
    ),
    (
        "tech_software_engineer",
        "recruiter_screen",
        [{"communication": 4, "motivation": 3}],
        [{"communication": 2, "motivation": 5}],
    ),
    (
        "tech_software_engineer",
        "tech_screen",
        [{"problem_solving": 4, "code_quality": 4}],
        [{"problem_solving": 2, "code_quality": 4}],
    ),
    (
        "tech_software_engineer",
        "interview_loop",
        [{"score": 4, "signals": ["ownership"]}, {"score": 4, "notes": "Strong"}],
        [{"score": 5}],
    ),
    (
        "tech_software_engineer",
        "debrief",
        [{"recommendation": "hire"}],
        [{"recommendation": "no_hire"}],
    ),
]


def test_gated_stage_cases_cover_every_gated_stage():
    covered = {(slug, stage) for slug, stage, _, _ in GATED_STAGE_CASES}
    actual = {
        (seed.slug, stage.key)
        for seed in load_seed_pipelines()
        for stage in seed.definition.stages
        if stage.gate is not None
    }
    assert covered == actual


@pytest.mark.parametrize(("slug", "stage_key", "good", "bad"), GATED_STAGE_CASES)
def test_gated_stage_passes_good_and_blocks_bad(slug, stage_key, good, bad):
    seed = seed_by_slug(slug)
    stage = next(s for s in seed.definition.stages if s.key == stage_key)
    assert stage.form_key is not None
    form = seed.forms[stage.form_key]
    # Every sample must be a valid submission of the stage's form, or the test proves nothing
    for data in [*good, *bad]:
        assert validate_submission(form, data) == []
    assert evaluate_gate(stage.gate, {stage.form_key: good}).passed
    # A stage with no failing sample (count-only gate) is checked with no submissions
    failing = {stage.form_key: bad} if bad else {}
    assert not evaluate_gate(stage.gate, failing).passed


def test_deped_seed_has_acknowledgement_email():
    email = seed_by_slug("deped_teacher_1").emails["acknowledgement"]
    assert email.key == "acknowledgement"
    assert "{{ job.title }}" in email.subject
    for body in (email.html, email.text):
        assert "{{ candidate.full_name }}" in body
        assert "{{ application.id }}" in body


def test_missing_email_template_is_a_seed_problem(tmp_path: Path):
    seeds_dir = copy_seeds(tmp_path)
    (seeds_dir / "deped_teacher_1" / "emails" / "acknowledgement.html.j2").unlink()
    assert "deped_teacher_1: send_email template 'acknowledgement' is missing html.j2" in (
        problems_of(seeds_dir)
    )


def test_email_template_syntax_error_is_a_seed_problem(tmp_path: Path):
    seeds_dir = copy_seeds(tmp_path)
    (seeds_dir / "deped_teacher_1" / "emails" / "acknowledgement.txt.j2").write_text(
        "Hello {% if candidate.full_name %}"
    )
    problems = problems_of(seeds_dir)
    assert "deped_teacher_1: email template 'acknowledgement' txt.j2:" in problems


def write_docx_with_text(path: Path, text: str) -> None:
    """Write a one-paragraph DOCX holding `text` verbatim."""
    document = Document()
    document.add_paragraph(text)
    document.save(str(path))


def appointment_paper_path(seeds_dir: Path) -> Path:
    """Path of the DepEd appointment paper template inside a seeds copy."""
    return seeds_dir / "deped_teacher_1" / "documents" / "appointment_paper.docx"


def test_deped_seed_has_appointment_paper_document():
    document = seed_by_slug("deped_teacher_1").documents["appointment_paper"]
    assert document.key == "appointment_paper"
    assert document.docx.startswith(b"PK")


def test_missing_document_template_is_a_seed_problem(tmp_path: Path):
    seeds_dir = copy_seeds(tmp_path)
    appointment_paper_path(seeds_dir).unlink()
    assert "deped_teacher_1: generate_document template 'appointment_paper' is missing" in (
        problems_of(seeds_dir)
    )


def test_document_template_syntax_error_is_a_seed_problem(tmp_path: Path):
    seeds_dir = copy_seeds(tmp_path)
    write_docx_with_text(appointment_paper_path(seeds_dir), "Dear {{ candidate.full_name ")
    assert "deped_teacher_1: document template 'appointment_paper':" in problems_of(seeds_dir)


def test_non_zip_document_template_is_a_seed_problem(tmp_path: Path):
    seeds_dir = copy_seeds(tmp_path)
    appointment_paper_path(seeds_dir).write_bytes(b"not a zip")
    assert "deped_teacher_1: document template 'appointment_paper':" in problems_of(seeds_dir)


def test_document_template_unknown_variable_is_a_seed_problem(tmp_path: Path):
    seeds_dir = copy_seeds(tmp_path)
    write_docx_with_text(appointment_paper_path(seeds_dir), "Mail {{ candidate_email }}")
    problems = problems_of(seeds_dir)
    assert "document template 'appointment_paper' uses unknown variable" in problems
    assert "candidate_email" in problems
