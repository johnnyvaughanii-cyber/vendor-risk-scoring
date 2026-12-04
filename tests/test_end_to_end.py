"""End-to-end tests: run the real sample data through the full pipeline."""
import shutil

import pytest

import score_vendors
from score_vendors import (INPUT_FILES, ROOT, assess_vendor, load_config, load_inputs, sha256,
                           write_follow_ups, write_register, write_workpaper)

# vendor: (inherent tier, control strength, residual tier, follow-up items)
EXPECTED = {
    "V01": ("Critical", 96.6, "Moderate", 3),
    "V02": ("Critical", 86.2, "High", 4),
    "V03": ("High", 42.0, "Critical", 19),
    "V04": ("High", 96.9, "Low", 3),
    "V05": ("High", 78.9, "Moderate", 13),
    "V06": ("Moderate", 87.2, "Low", 3),
    "V07": ("High", 81.1, "Moderate", 7),
    "V08": ("Low", None, "Low", 0),
}


def run_all():
    cfg, questions = load_config(ROOT / "config")
    profiles, responses = load_inputs(questions)
    return cfg, [assess_vendor(p, questions, responses, cfg) for p in profiles]


def test_sample_vendors_match_expected_results():
    _, assessments = run_all()
    actual = {}
    for a in assessments:
        strength = a["controls"]["strength"] if a["controls"] else None
        actual[a["profile"]["vendor_id"]] = (a["inherent"]["tier"], strength,
                                              a["residual"]["tier"], len(a["follow_ups"]))
    assert actual == EXPECTED


def write_outputs(out_dir):
    cfg, assessments = run_all()
    hashes = {name: sha256(ROOT / name) for name in INPUT_FILES}
    out_dir.mkdir(parents=True)
    write_register(assessments, out_dir)
    write_follow_ups(assessments, out_dir)
    for a in assessments:
        write_workpaper(a, cfg, hashes, out_dir)


def fingerprints(folder):
    return {f.relative_to(folder).as_posix(): sha256(f) for f in folder.rglob("*") if f.is_file()}


def test_same_inputs_produce_identical_outputs(tmp_path):
    write_outputs(tmp_path / "first")
    write_outputs(tmp_path / "second")
    first, second = fingerprints(tmp_path / "first"), fingerprints(tmp_path / "second")
    assert len(first) == 10
    assert first == second


def test_duplicate_answer_is_rejected(tmp_path, monkeypatch):
    shutil.copytree(ROOT / "data", tmp_path / "data")
    with open(tmp_path / "data" / "questionnaire_responses.csv", "a", encoding="utf-8") as f:
        f.write("\nV01,IA-01,No,,,second answer to the same question")
    monkeypatch.setattr(score_vendors, "ROOT", tmp_path)
    _, questions = load_config(ROOT / "config")
    with pytest.raises(ValueError, match="Duplicate response"):
        load_inputs(questions)