# RQ2: Impact on Coding-Agent Repairs and Efficiency

This folder contains the data and reproduction script for **Section 4.3 (RQ2)**, evaluating three GPT-5.6 tiers (Luna, Terra, and Sol) on 20 SWE-bench Verified Python issues (6 Django, 6 Sphinx, 5 SymPy, 2 pytest, 1 xarray) under Codex at low effort (120 runs total: Baseline issue prompt vs. MAGE-KG model brief).

## Data Files

- `data/summary.csv` — Per-tier Baseline vs. MAGE-KG pass counts, wins/losses, net percentage-point gain, and exact two-sided paired binomial $p$-values.
- `data/attempts.csv` — All 120 individual run records (pass status, wall-clock seconds, input/output tokens, target-file edit indicators, and patch hashes).
- `data/pairs.csv` — Per-issue Baseline vs. MAGE-KG pass matrix across Luna, Terra, and Sol.
- `data/stability.csv` — Leave-one-issue-out ranking and gain stability checks (`16/20` for strict $\text{Sol} > \text{Terra} > \text{Luna}$ baseline order plus positive gains across all three tiers; `18/20` for strictly decreasing gains).

## Reproduce Table 4 & Figure 4a–4b

```bash
python3 scripts/reproduce_rq2.py
```
