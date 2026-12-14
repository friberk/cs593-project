# RQ1: Model Derivation Quality, Grounding, and Cost

This folder contains the data and reproduction script for **Section 4.2 (RQ1)**, comparing MAGE-KG derived models on 18 multi-language repositories selected from the SpecMine corpus against all 131 real-world Spec-Driven Development (SDD) repositories.

## Data Files

- `data/sdd_metrics.csv` — Coverage, test linking, and path validity metrics for all 131 SpecMine SDD repositories.
- `data/overall.csv` — Coverage, test linking, `@code` link validity, TLA+ entry-point coverage, TLC verdicts, wall-clock time, and token usage for the 18 MAGE-KG runs (`gpt-6-luna`).
- `data/derivation_set.csv` — The 18 selected multi-language repositories (Python, TypeScript, JavaScript, Go, Rust).
- `data/prices.json` — Token pricing used to estimate API cost per repository.
- `data/rq1_qualitative_sdd_vs_mage.csv` & `.json` — 1–5 LLM-as-a-judge (Gemini 4 Neon) scores and rationales comparing each repository's existing SDD specs against its MAGE-KG model across the same 18 repositories.
- `artifacts/derived_models.zip` — Complete MAGE-KG derived models (SysML files, TLA+ specifications, TLC configs, verdicts, and views) for all 18 repositories.
- `artifacts/target_repositories.zip` — Source code, test files, documentation, and original SDD specifications for all 18 evaluated repositories (excluding `.git`, build caches, and >200 KB binary media/dataset fixtures).

## Reproduce Statistics & Figure 3a–3c

```bash
python3 scripts/reproduce_rq1.py
```
