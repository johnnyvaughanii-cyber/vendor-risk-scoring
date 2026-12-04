# Vendor Risk Scoring

A config-driven vendor risk scorer that produces audit-ready workpapers. It scores 8 fictional vendors for a fictional consumer lender against a 33-question questionnaire mapped to 15 SIG risk domains.

## Why I built it

I built this for mid-level GRC Analyst and TPRM Analyst roles. Those roles need third-party risk assessments that are consistent across vendors and defensible to an auditor. This repo shows how I make scoring repeatable: every rule lives in config, every point traces to an answer, and every run is fingerprinted.

## Results from the sample run

| Vendor | Service | Inherent | Control strength | Residual | Disposition |
|---|---|---|---|---|---|
| V01 Loanquay | Loan servicing platform | Critical | 96.6 Strong | Moderate | Approve; track follow-ups |
| V02 Verimarrow | Identity verification and KYC API | Critical | 86.2 Strong | High | Conditional approval |
| V03 Fenwright IT Services | Managed IT services | High | 42.0 Inadequate | Critical | Escalate to risk committee |
| V04 Helpcairn | Customer support ticketing | High | 96.9 Strong | Low | Approve |
| V05 Scrivenmoor AI | AI document extraction | High | 78.9 Adequate | Moderate | Approve; track follow-ups |
| V06 Postmeadow | Email marketing | Moderate | 87.2 Strong | Low | Approve |
| V07 Shredwick Records Management | Records storage and shredding | High | 81.1 Adequate | Moderate | Approve; track follow-ups |
| V08 Quillfen Office Supply | Office supplies | Low | Not assessed | Low | Approve |

3 cases show the rules at work:

- **Verimarrow** answered "Yes" on SOC 2 and admin MFA but wouldn't provide the evidence. Its controls score Strong overall, which the matrix rates Moderate. The 2 failed key controls raise it to High. [Workpaper](output/run-20261204T045420Z/workpapers/V02.md)
- **Fenwright** left 7 questions blank and omitted 2 more. Its controls score Inadequate, so it's escalated. [Workpaper](output/run-20261204T045420Z/workpapers/V03.md)
- **Shredwick** scores 5 points, which is Moderate, but it holds regulated loan files, so a floor raises it to High. Its 9 justified N/A answers drop out of the math. [Workpaper](output/run-20261204T045420Z/workpapers/V07.md)

## How the scoring works

1. **Inherent risk.** The business owner answers 4 profiling questions: data type, data volume, system access, and criticality. Points set the tier. Regulated data, privileged access, or a critical process sets a minimum of High.
2. **Questionnaire scope.** Low vendors get no questionnaire. Moderate vendors get 17 questions, High vendors get 32, and Critical vendors get all 33.
3. **Answer scoring.** Each answer gets a gap from 0.0 to 1.0. A Yes or Partial without required evidence scores 1.0. N/A with a justification is excluded. N/A without one scores 1.0.
4. **Control strength** = 100 x (1 - weighted gaps / total weight). Strong is 85 and up, Adequate 70, Weak 50, and Inadequate below 50.
5. **Residual risk.** A matrix combines the inherent tier and the control strength band. A failed key control (IA-02, AC-01, AM-01, or IM-02) sets a minimum of High.
6. **Outcomes.** Disposition follows residual risk. Reassessment frequency follows inherent risk. Follow-up items are due in 30 days for key controls and 90 days otherwise.

Every number lives in `config/scoring.toml`. The code holds none. A methodology change is a reviewable diff, and every workpaper records the config file's SHA-256.

## What's in the repo

```
config/scoring.toml                Weights, thresholds, residual matrix, and outcomes
config/questions.toml              33 questions with weight, key flag, scope, and evidence rules
data/vendor_profiles.csv           Profiling answers for 8 vendors
data/questionnaire_responses.csv   209 vendor answers
scorer/engine.py                   Scoring logic
score_vendors.py                   Reads the inputs and writes the outputs
tests/                             25 pytest tests
output/run-20261204T045420Z/       Sample run: register, follow-ups, 8 workpapers, run log, SHA256SUMS
```

## How to run it

It requires Python 3.11 or later. The scorer uses only the standard library.

```
git clone https://github.com/johnnyvaughanii-cyber/vendor-risk-scoring.git
cd vendor-risk-scoring
python score_vendors.py
```

Each run writes a new timestamped folder under `output/` and never overwrites an earlier run.

To run the tests:

```
python -m pip install pytest
python -m pytest
```

To confirm the sample run hasn't been altered:

```
cd output/run-20261204T045420Z
sha256sum -c SHA256SUMS
```

On Windows, compare `Get-FileHash <file>` against the matching line in `SHA256SUMS`.

## Controls on the scorer itself

- **Fails closed.** Unknown answer values, unknown vendors or questions, and duplicate answers stop the run.
- **Reperformable.** The same inputs and config produce byte-identical outputs, and a test proves it.
- **Traceable.** Each workpaper records the SHA-256 of all 4 inputs. The run log fingerprints every output.
- **Byte-exact in git.** `.gitattributes` stops line-ending conversion, so fingerprints match on any machine.
- **Human review.** The scorer prepares each workpaper and recommends a disposition. A reviewer signs off. It doesn't approve vendors.

## What I'd do differently in production

- **Evidence review.** The scorer checks that evidence was provided, not that it's adequate. In production, an analyst reviews each artifact and records a conclusion before the score is final.
- **Source system.** Responses would come from the TPRM platform's export or API, not hand-maintained CSVs.
- **Alternative assurance.** IA-02 accepts a SOC 2 Type 2 report or an ISO/IEC 27001 certificate. A production version would map other reports, such as PCI DSS AOCs, and track report periods and bridge letters.
- **CI.** I'd run the tests on every pull request with GitHub Actions and require review for any config change.
- **Calibration.** I'd validate the weights and thresholds against historical vendor incidents before relying on them.

## What I learned

- Git for Windows changed my files' line endings on commit, so the SHA-256 on my disk didn't match the committed file. Marking inputs and outputs `-text` in `.gitattributes` fixed it.
- My first sample data never triggered the key control floor. I caught it by running every vendor against a hand-calculated answer key. Test data has to exercise every rule, or the output can't show the rule works.
- I changed a threshold on purpose to confirm the boundary test would fail. It did, and then I restored the config with `git restore`.
- In TOML, a key written after a section header belongs to that section, so placement matters.

## Notes

Domain names come from the SIG risk domains that Shared Assessments publishes. The questions are original. SIG content is licensed and isn't reproduced here, and this project isn't affiliated with Shared Assessments. All companies and data are fictional.