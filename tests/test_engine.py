"""Tests for the scoring rules. Each test pins down 1 rule from config/scoring.toml."""
from pathlib import Path

import pytest

from scorer.engine import evaluate_controls, inherent_risk, load_config, residual_risk, score_answer

CONFIG_DIR = Path(__file__).parent.parent / "config"


@pytest.fixture(scope="module")
def cfg():
    config, _ = load_config(CONFIG_DIR)
    return config


def profile(**answers):
    """A test vendor with every factor at its lowest, unless the test says otherwise."""
    base = {"vendor_id": "T01", "data_type": "none", "data_volume": "none",
            "system_access": "none", "criticality": "low"}
    base.update(answers)
    return base


# ---------- Inherent risk ----------

def test_points_add_up(cfg):
    result = inherent_risk(profile(data_type="confidential", data_volume="under_10k"), cfg)
    assert result["total"] == 3
    assert result["tier"] == "Moderate"


def test_7_points_is_high(cfg):
    # 2 + 2 + 2 + 1 = 7, exactly the High minimum
    p = profile(data_type="confidential", data_volume="10k_to_100k",
                system_access="integrated", criticality="moderate")
    assert inherent_risk(p, cfg)["tier"] == "High"


def test_6_points_stays_moderate(cfg):
    # 2 + 3 + 1 + 0 = 6, 1 point below High
    p = profile(data_type="confidential", data_volume="over_100k", system_access="vendor_hosted")
    assert inherent_risk(p, cfg)["tier"] == "Moderate"


def test_regulated_data_floor_raises_to_high(cfg):
    # The Shredwick case: 5 points is Moderate, but regulated data sets a floor of High
    result = inherent_risk(profile(data_type="regulated", data_volume="under_10k"), cfg)
    assert result["total"] == 5
    assert result["tier_by_points"] == "Moderate"
    assert result["tier"] == "High"


def test_floor_never_lowers_a_tier(cfg):
    p = profile(data_type="regulated", data_volume="over_100k",
                system_access="vendor_hosted", criticality="critical")
    assert inherent_risk(p, cfg)["tier"] == "Critical"


def test_unknown_answer_is_rejected(cfg):
    with pytest.raises(ValueError):
        inherent_risk(profile(data_type="regulatd"), cfg)

# ---------- Answer scoring ----------

def question(evidence_from="High", key=False, weight=2):
    """A test question. Evidence is required from High tier up unless the test says otherwise."""
    return {"id": "T-01", "domain": "Test", "text": "", "weight": weight, "key": key,
            "applies_from": "Moderate", "evidence_from": evidence_from, "evidence_request": ""}


def reply(answer, evidence="", justification=""):
    """A test answer row, shaped like a row from questionnaire_responses.csv."""
    return {"answer": answer, "evidence_ref": evidence, "na_justification": justification, "vendor_comment": ""}


def test_yes_with_evidence_scores_zero(cfg):
    gap, rule, issue = score_answer(question(), reply("Yes", "proof.pdf"), "High", cfg)
    assert gap == 0.0 and issue is None


def test_yes_without_required_evidence_scores_as_failed(cfg):
    gap, rule, issue = score_answer(question(), reply("Yes"), "High", cfg)
    assert gap == 1.0
    assert issue == "Evidence not provided"


def test_partial_without_required_evidence_scores_as_failed(cfg):
    gap, _, issue = score_answer(question(), reply("Partial"), "High", cfg)
    assert gap == 1.0 and issue == "Evidence not provided"


def test_yes_without_evidence_below_evidence_tier_is_accepted(cfg):
    # Moderate vendor; this question needs evidence only from High up
    gap, rule, issue = score_answer(question(), reply("Yes"), "Moderate", cfg)
    assert gap == 0.0 and rule == "Yes; evidence not required at this tier"


def test_partial_scores_half(cfg):
    gap, _, issue = score_answer(question(), reply("Partial", "proof.pdf"), "High", cfg)
    assert gap == 0.5 and issue == "Control partially in place"


def test_blank_answer_is_no_response(cfg):
    gap, _, issue = score_answer(question(), reply(""), "High", cfg)
    assert gap == 1.0 and issue == "No response"


def test_missing_row_is_no_response(cfg):
    gap, _, issue = score_answer(question(), None, "High", cfg)
    assert gap == 1.0 and issue == "No response"


def test_na_with_justification_is_excluded(cfg):
    gap, _, issue = score_answer(question(), reply("N/A", justification="No cloud hosting"), "High", cfg)
    assert gap is None and issue is None


def test_na_without_justification_scores_as_failed(cfg):
    gap, _, issue = score_answer(question(), reply("N/A"), "High", cfg)
    assert gap == 1.0 and issue == "N/A without justification"


def test_invalid_answer_is_rejected(cfg):
    with pytest.raises(ValueError):
        score_answer(question(), reply("Maybe"), "High", cfg)

# ---------- Control strength and residual risk ----------

def controls(band, key_failures=()):
    """A test controls result with a given band and any failed key controls."""
    return {"band": band, "key_failures": list(key_failures)}


def test_control_strength_formula(cfg):
    # Your Step 6 example: weights 3, 2, 1 answered Yes, Partial, No
    # gaps 0 + 1 + 1 = 2 of 6, so strength is 66.7, which is Weak
    qs = [dict(question(weight=3), id="Q1"), dict(question(weight=2), id="Q2"), dict(question(weight=1), id="Q3")]
    responses = {("T01", "Q1"): reply("Yes", "p.pdf"),
                 ("T01", "Q2"): reply("Partial", "p.pdf"),
                 ("T01", "Q3"): reply("No")}
    result = evaluate_controls("T01", "High", qs, responses, cfg)
    assert result["weighted_gaps"] == 2.0
    assert result["total_weight"] == 6
    assert result["strength"] == 66.7
    assert result["band"] == "Weak"


def test_matrix_lookup(cfg):
    assert residual_risk("High", controls("Adequate"), cfg)["tier"] == "Moderate"


def test_key_control_failure_raises_to_high(cfg):
    # The Verimarrow case: Critical x Strong = Moderate, but a failed key control sets a floor of High
    result = residual_risk("Critical", controls("Strong", ["IA-02"]), cfg)
    assert result["tier"] == "High"
    assert "raised to High" in result["basis"]


def test_key_control_floor_never_lowers(cfg):
    assert residual_risk("High", controls("Inadequate", ["AC-01"]), cfg)["tier"] == "Critical"


def test_low_vendor_is_not_assessed(cfg):
    result = residual_risk("Low", None, cfg)
    assert result["tier"] == "Low"
    assert result["basis"].startswith("Not assessed")


def test_all_justified_na_falls_back_to_inherent(cfg):
    responses = {("T01", "T-01"): reply("N/A", justification="Paper records only")}
    result = evaluate_controls("T01", "High", [question()], responses, cfg)
    assert result["strength"] is None
    assert residual_risk("High", result, cfg)["tier"] == "High"