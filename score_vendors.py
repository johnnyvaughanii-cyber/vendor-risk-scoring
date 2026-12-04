"""Run the vendor risk assessment and write audit-ready outputs.

Usage:  python score_vendors.py
Reads config/ and data/, then writes a new run folder under output/.
"""
import csv
import hashlib
import json
import platform
from datetime import datetime, timezone
from pathlib import Path

from scorer.engine import assess_vendor, load_config

ROOT = Path(__file__).parent
INPUT_FILES = [
    "config/scoring.toml",
    "config/questions.toml",
    "data/vendor_profiles.csv",
    "data/questionnaire_responses.csv",
]


def sha256(path):
    """Return the SHA-256 fingerprint of a file's exact bytes."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_csv(path):
    """Read a CSV into a list of rows. utf-8-sig ignores the hidden marker Excel adds to the start of a file."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def load_inputs(questions):
    """Read both data files and reject anything the scorer can't trust."""
    profiles = read_csv(ROOT / "data/vendor_profiles.csv")
    vendor_ids = [p["vendor_id"] for p in profiles]
    if len(vendor_ids) != len(set(vendor_ids)):
        raise ValueError("vendor_profiles.csv has a duplicate vendor_id")

    question_ids = {q["id"] for q in questions}
    responses = {}
    for row in read_csv(ROOT / "data/questionnaire_responses.csv"):
        key = (row["vendor_id"], row["question_id"])
        if row["vendor_id"] not in vendor_ids:
            raise ValueError(f"Response for unknown vendor {row['vendor_id']}")
        if row["question_id"] not in question_ids:
            raise ValueError(f"Response for unknown question {row['question_id']}")
        if key in responses:
            raise ValueError(f"Duplicate response for {key[0]} {key[1]}")
        responses[key] = row
    return profiles, responses


def write_register(assessments, out_dir):
    """One row per vendor: the summary a TPRM program tracks."""
    columns = ["vendor_id", "vendor_name", "service", "business_owner", "assessment_date",
               "inherent_points", "inherent_tier", "control_strength", "control_band",
               "key_control_failures", "residual_tier", "disposition", "open_follow_ups",
               "next_reassessment"]
    with open(out_dir / "risk_register.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(columns)
        for a in assessments:
            p, c = a["profile"], a["controls"]
            writer.writerow([
                p["vendor_id"], p["vendor_name"], p["service"], p["business_owner"], p["assessment_date"],
                a["inherent"]["total"], a["inherent"]["tier"],
                c["strength"] if c else "Not assessed",
                c["band"] if c else "Not assessed",
                "; ".join(c["key_failures"]) if c else "",
                a["residual"]["tier"], a["disposition"], len(a["follow_ups"]),
                a["next_reassessment"],
            ])


def write_follow_ups(assessments, out_dir):
    """One row per open item: what each vendor owes and by when."""
    columns = ["vendor_id", "vendor_name", "question_id", "domain", "key_control",
               "issue", "request", "due_date"]
    with open(out_dir / "follow_up_items.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(columns)
        for a in assessments:
            for item in a["follow_ups"]:
                writer.writerow([a["profile"]["vendor_id"], a["profile"]["vendor_name"],
                                 item["question_id"], item["domain"], "Yes" if item["key_control"] else "No",
                                 item["issue"], item["request"], item["due_date"]])


def md(value):
    """Make a value safe to put inside a Markdown table cell."""
    return str(value).replace("|", "\\|").replace("\n", " ")


def write_workpaper(a, cfg, hashes, out_dir):
    """Write 1 Markdown workpaper that traces every point to an answer and a rule."""
    p, inh, c, res = a["profile"], a["inherent"], a["controls"], a["residual"]

    # Header: who, what, and the exact inputs and rules used
    out = [
        f"# Vendor Risk Workpaper: {p['vendor_id']} {p['vendor_name']}",
        "",
        "| | |",
        "|---|---|",
        f"| Service | {md(p['service'])} |",
        f"| Business owner | {md(p['business_owner'])} |",
        f"| Assessment date | {p['assessment_date']} |",
        f"| Methodology version | {cfg['methodology_version']} |",
    ]
    for name in INPUT_FILES:
        out.append(f"| SHA-256 of `{name}` | `{hashes[name]}` |")

    # Conclusion first, so a reader gets the answer before the detail
    out += [
        "",
        "## Conclusion",
        "",
        f"- **Residual risk:** {res['tier']}",
        f"- **Disposition:** {a['disposition']}",
        f"- **Basis:** {res['basis']}",
        f"- **Open follow-up items:** {len(a['follow_ups'])}",
        f"- **Next reassessment:** {a['next_reassessment']}",
    ]

    # Section 1: inherent risk
    out += ["", "## 1. Inherent risk", "", "| Factor | Answer | Points |", "|---|---|---|"]
    for field, points in inh["points"].items():
        out.append(f"| {field} | {p[field]} | {points} |")
    floors = ", ".join(inh["floors_triggered"]) or "None"
    out += [
        f"| **Total** | | **{inh['total']}** |",
        "",
        f"Tier by points: {inh['tier_by_points']}. Floors triggered: {floors}. Inherent tier: **{inh['tier']}**.",
    ]

    # Section 2: every question, answer, rule, and gap
    out += ["", "## 2. Control evaluation", ""]
    if c is None:
        out.append("Not assessed. Vendors below the questionnaire threshold receive no questionnaire.")
    else:
        out += [
            "| Question | Domain | Weight | Key | Answer | Evidence | Rule applied | Gap | Weighted gap | Comment |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for line in c["lines"]:
            q, resp = line["question"], line["response"]
            if resp is None:
                answer, evidence, comment = "(not in response file)", "", ""
            else:
                answer = resp["answer"].strip() or "(blank)"
                evidence = resp["evidence_ref"].strip()
                comment = resp["vendor_comment"].strip() or resp["na_justification"].strip()
            key = "Yes" if q["key"] else "No"
            gap = "Excluded" if line["gap"] is None else line["gap"]
            weighted = "" if line["gap"] is None else line["gap"] * q["weight"]
            out.append(f"| {q['id']} | {q['domain']} | {q['weight']} | {key} | {md(answer)} | {md(evidence)} "
                       f"| {line['rule']} | {gap} | {weighted} | {md(comment)} |")
        if c["strength"] is None:
            strength = "Not calculated; no scorable answers"
        else:
            strength = (f"100 x (1 - {c['weighted_gaps']} / {c['total_weight']}) = "
                        f"{c['strength']} ({c['band']})")
        out += [
            "",
            f"**Control strength:** {strength}",
            "",
            f"**Key control failures:** {', '.join(c['key_failures']) or 'None'}",
        ]

    # Section 3: what the vendor owes and by when
    out += ["", "## 3. Follow-up items", ""]
    if a["follow_ups"]:
        out += ["| Question | Key | Issue | Request | Due |", "|---|---|---|---|---|"]
        for item in a["follow_ups"]:
            key = "Yes" if item["key_control"] else "No"
            out.append(f"| {item['question_id']} | {key} | {item['issue']} | {md(item['request'])} | {item['due_date']} |")
    else:
        out.append("None.")

    # Sign-off: the scorer prepares, a person reviews
    out += [
        "",
        "## Review",
        "",
        "| Role | Name | Date |",
        "|---|---|---|",
        "| Prepared by | score_vendors.py (automated) | |",
        "| Reviewed by | | |",
    ]

    path = out_dir / "workpapers" / f"{p['vendor_id']}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")


def write_run_log(run_dir, run_id, cfg, hashes, assessments):
    """Record what ran and on which inputs, then fingerprint every output file."""
    outputs = {}
    for f in sorted(run_dir.rglob("*")):
        if f.is_file():
            outputs[f.relative_to(run_dir).as_posix()] = sha256(f)

    residual_counts = {tier: 0 for tier in cfg["tiers"]}
    for a in assessments:
        residual_counts[a["residual"]["tier"]] += 1

    log = {
        "run_id": run_id,
        "methodology_version": cfg["methodology_version"],
        "python_version": platform.python_version(),
        "inputs": hashes,
        "vendors_scored": len(assessments),
        "residual_risk_counts": residual_counts,
        "outputs": outputs,
    }
    (run_dir / "run_log.json").write_text(json.dumps(log, indent=2) + "\n", encoding="utf-8", newline="\n")

    # Standard checksum file covering every output, including the run log
    lines = []
    for f in sorted(run_dir.rglob("*")):
        if f.is_file() and f.name != "SHA256SUMS":
            lines.append(f"{sha256(f)}  {f.relative_to(run_dir).as_posix()}")
    (run_dir / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def main():
    hashes = {name: sha256(ROOT / name) for name in INPUT_FILES}
    cfg, questions = load_config(ROOT / "config")
    profiles, responses = load_inputs(questions)
    assessments = [assess_vendor(p, questions, responses, cfg) for p in profiles]

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = ROOT / "output" / f"run-{run_id}"
    run_dir.mkdir(parents=True)
    write_register(assessments, run_dir)
    write_follow_ups(assessments, run_dir)
    for a in assessments:
        write_workpaper(a, cfg, hashes, run_dir)
    write_run_log(run_dir, run_id, cfg, hashes, assessments)
    print(f"Scored {len(assessments)} vendors. Output: {run_dir.relative_to(ROOT)}")


if __name__ == "__main__":
    main()