"""Seed pipelines: both load, validate against the engine, and gate realistically."""

import json
import shutil
from pathlib import Path

import pytest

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
