"""Scoring engine: applies the rules in config/ to one vendor at a time.

Every number comes from the config files. This file holds logic only.
"""
import calendar
import tomllib
from datetime import date, timedelta
from pathlib import Path


def load_config(config_dir):
    """Read scoring.toml and questions.toml and return them."""
    config_dir = Path(config_dir)
    with open(config_dir / "scoring.toml", "rb") as f:
        cfg = tomllib.load(f)
    with open(config_dir / "questions.toml", "rb") as f:
        questions = tomllib.load(f)["question"]
    return cfg, questions


def tier_rank(tier, cfg):
    """Turn a tier name into a number so tiers can be compared: Low=0 up to Critical=3."""
    return cfg["tiers"].index(tier)


PROFILE_FIELDS = ["data_type", "data_volume", "system_access", "criticality"]


def inherent_risk(profile, cfg):
    """Score the 4 profiling answers, pick the tier, then apply any floors."""
    points = {}
    for field in PROFILE_FIELDS:
        answer = profile[field]
        allowed = cfg["inherent"]["points"][field]
        if answer not in allowed:
            raise ValueError(f"{profile['vendor_id']}: '{answer}' is not an allowed {field} value")
        points[field] = allowed[answer]
    total = sum(points.values())

    # Highest tier whose minimum the total meets
    tier_by_points = cfg["tiers"][0]
    for tier, minimum in cfg["inherent"]["tier_minimums"].items():
        if total >= minimum and tier_rank(tier, cfg) > tier_rank(tier_by_points, cfg):
            tier_by_points = tier

    # Floors can only raise the tier, never lower it
    tier = tier_by_points
    floors_triggered = []
    for floor in cfg["inherent"]["floor"]:
        if profile[floor["field"]] == floor["value"]:
            floors_triggered.append(floor["reason"])
            if tier_rank(floor["minimum_tier"], cfg) > tier_rank(tier, cfg):
                tier = floor["minimum_tier"]

    return {
        "points": points,
        "total": total,
        "tier_by_points": tier_by_points,
        "floors_triggered": floors_triggered,
        "tier": tier,
    }


def score_answer(question, response, tier, cfg):
    """Score 1 answer. Returns the gap, the rule applied, and a follow-up issue (or None).

    A gap of None means the question is excluded (N/A with a justification).
    """
    gaps = cfg["answer_gaps"]
    answer = (response or {}).get("answer", "").strip()
    evidence = (response or {}).get("evidence_ref", "").strip()
    justification = (response or {}).get("na_justification", "").strip()

    evidence_from = question["evidence_from"]
    evidence_required = evidence_from != "Never" and tier_rank(tier, cfg) >= tier_rank(evidence_from, cfg)

    if answer == "N/A":
        if justification:
            return None, "N/A with justification; excluded", None
        return gaps["na_unjustified"], "N/A without justification", "N/A without justification"
    if answer == "":
        return gaps["no_response"], "No response", "No response"
    if answer in ("Yes", "Partial") and evidence_required and not evidence:
        return gaps["unsupported_claim"], f"{answer} claimed; required evidence not provided", "Evidence not provided"
    if answer == "Yes":
        rule = "Yes; evidence on file" if evidence else "Yes; evidence not required at this tier"
        return gaps["yes"], rule, None
    if answer == "Partial":
        return gaps["partial"], "Partial", "Control partially in place"
    if answer == "No":
        return gaps["no"], "No", "Control not in place"
    raise ValueError(f"{question['id']}: '{answer}' is not an allowed answer (Yes, Partial, No, N/A, or blank)")


def evaluate_controls(vendor_id, tier, questions, responses, cfg):
    """Score every question that applies to this tier and calculate control strength."""
    lines = []
    weighted_gaps = 0.0
    total_weight = 0
    for q in questions:
        if tier_rank(tier, cfg) < tier_rank(q["applies_from"], cfg):
            continue  # this question isn't sent at this tier
        response = responses.get((vendor_id, q["id"]))
        gap, rule, issue = score_answer(q, response, tier, cfg)
        if gap is not None:
            weighted_gaps += gap * q["weight"]
            total_weight += q["weight"]
        lines.append({"question": q, "response": response, "gap": gap, "rule": rule, "issue": issue})

    strength = None
    band = None
    if total_weight > 0:
        strength = round(100 * (1 - weighted_gaps / total_weight), 1)
        best = -1
        for name, minimum in cfg["control_strength_bands"].items():
            if strength >= minimum and minimum > best:
                band, best = name, minimum

    key_failures = []
    for line in lines:
        if line["question"]["key"] and line["gap"] is not None and line["gap"] > 0:
            key_failures.append(line["question"]["id"])

    return {"lines": lines, "weighted_gaps": weighted_gaps, "total_weight": total_weight,
            "strength": strength, "band": band, "key_failures": key_failures}


def residual_risk(inherent_tier, controls, cfg):
    """Look up residual risk in the matrix, then apply the key control floor."""
    rules = cfg["residual_rules"]
    if tier_rank(inherent_tier, cfg) < tier_rank(rules["not_assessed_below"], cfg):
        return {"tier": inherent_tier, "basis": "Not assessed; below questionnaire threshold"}
    if controls["band"] is None:
        return {"tier": inherent_tier, "basis": "No scorable answers; residual set to inherent tier"}

    tier = cfg["residual_matrix"][inherent_tier][controls["band"]]
    basis = f"Matrix: {inherent_tier} inherent x {controls['band']} controls = {tier}"
    floor = rules["key_control_failure_floor"]
    if controls["key_failures"] and tier_rank(floor, cfg) > tier_rank(tier, cfg):
        basis += f"; raised to {floor} by key control failure ({', '.join(controls['key_failures'])})"
        tier = floor
    return {"tier": tier, "basis": basis}


def add_months(start, months):
    """Add whole months to a date. Jan 31 plus 1 month lands on the last day of February."""
    month_index = start.month - 1 + months
    year = start.year + month_index // 12
    month = month_index % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def assess_vendor(profile, questions, responses, cfg):
    """Run the full assessment for 1 vendor: inherent risk, controls, residual risk, and outcomes."""
    assessed_on = date.fromisoformat(profile["assessment_date"])
    inherent = inherent_risk(profile, cfg)
    tier = inherent["tier"]

    controls = None
    if tier_rank(tier, cfg) >= tier_rank(cfg["residual_rules"]["not_assessed_below"], cfg):
        controls = evaluate_controls(profile["vendor_id"], tier, questions, responses, cfg)
    residual = residual_risk(tier, controls, cfg)

    follow_ups = []
    if controls:
        for line in controls["lines"]:
            if line["issue"]:
                q = line["question"]
                days = cfg["follow_up_days"]["key_control" if q["key"] else "other"]
                follow_ups.append({
                    "question_id": q["id"],
                    "domain": q["domain"],
                    "key_control": q["key"],
                    "issue": line["issue"],
                    "request": q["evidence_request"],
                    "due_date": (assessed_on + timedelta(days=days)).isoformat(),
                })

    return {
        "profile": profile,
        "inherent": inherent,
        "controls": controls,
        "residual": residual,
        "disposition": cfg["disposition"][residual["tier"]],
        "next_reassessment": add_months(assessed_on, cfg["reassessment_months"][tier]).isoformat(),
        "follow_ups": follow_ups,
    }