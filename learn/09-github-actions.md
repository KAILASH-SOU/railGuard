# 09 — GitHub Actions (CI)

## What It Is in One Sentence
GitHub Actions is a free cloud robot attached to your GitHub repo that automatically runs your linter, type-checker, tests, and benchmark every time you push code or open a pull request.

## The Problem It Solves
"It works on my laptop!" often hides missing dependencies, forgotten imports, or broken tests after a quick last-minute hackathon edit. CI catches regressions on a clean Ubuntu machine in seconds before you break `main`.

## How It Works Inside (Simply)
Think of a **checklist that runs automatically on a fresh rented laptop**:
- Trigger: `on: [push (main), pull_request (main)]`.
- GitHub spins up a clean `ubuntu-latest` VM.
- Steps run top to bottom: checkout repo → install Python 3.12 → `pip install -e ".[dev]"` → `ruff check` → `mypy` → `pytest -v` → `python -m evaluation.harness`.
- If **any** step exits non-zero, GitHub marks the commit red (`X`) so you notice immediately.

## Exactly How Fog Mode Uses It
Defined in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml). Five automated gates:
1. `ruff check src tests evaluation local_server.py`
2. `mypy` (strict mode across `src` and `evaluation`)
3. `pytest -v` (unit + Hypothesis + moto + E2E)
4. `python -m evaluation.harness` (verifies the benchmark still runs cleanly end-to-end)

## Why Chosen Over Two Alternatives
1. **No CI at all**: dangerous under hackathon sleep deprivation—easy to commit a broken edit 10 minutes before demo.
2. **Jenkins / self-hosted runner**: requires maintaining a separate CI server; GitHub Actions is built straight into the repo and free for public repositories.

## Limits, Costs, and Failure Modes
- **Cost**: Free for public repos (and generous monthly minutes on private free accounts).
- **No AWS secrets needed**: because core + moto tests run offline without real AWS credentials, CI never risks leaking keys.
- **Common failure**: forgetting to update `pyproject.toml` dependencies when importing a new package.

## 5 Interview Questions & Answers
1. **Q: Why does Fog Mode's CI pass with zero AWS credentials?**
   *A:* Clean Architecture (Ports & Adapters): core logic has zero AWS imports, and AWS adapter tests run against `moto` in memory.
2. **Q: What happens if a pull request breaks a Hypothesis invariant?**
   *A:* `pytest -v` exits non-zero, failing the `verify` job before merge.
3. **Q: Why run `evaluation.harness` in CI?**
   *A:* Smoke-checks that tuning/refactor changes never crash the simulation pipeline.
4. **Q: What's the difference between CI and CD?**
   *A:* CI = Continuous Integration (verify every push automatically). CD = Continuous Deployment (auto-deploying `sam deploy` to AWS once CI passes—easy future addition!).
5. **Q: What Python version does CI test?**
   *A:* Python `3.12`, matching Lambda's runtime in `template.yaml`.

## Mini-Exercise
Look at [`.github/workflows/ci.yml`](../.github/workflows/ci.yml). If you wanted CI to also fail whenever `docs/eval_comparison.svg` is out of date, which command would you add?
