# MAGE-KG: Governable Knowledge Graphs of Engineering Models for Coding Agents

**CS 59300 (AI-Assisted Software Engineering) — Final Course Project**  
Berk Cakar, Purdue University

MAGE-KG automates **Model-Based Agentic Software Engineering (MAGE)** on real codebases. It indexes a repository into a language-neutral code graph, orchestrates coding agents over the Agent Client Protocol (ACP) through an eight-stage derivation workflow to produce SysML models and TLA+ specifications, checks every stage with compilers, exact `@code` link checkers, and TLC, and exposes the resulting repo-local `.mage/` graph to coding agents via MCP, skills, and hooks.

## Repository Layout

```text
cs593-project/
├── mage-kg/                           # MAGE-KG implementation (engine, CLI, MCP server, derivation pipeline, skills, hooks)
├── evaluation/
│   ├── rq1_sdd_comparison/            # RQ1: Quantitative (18 vs. 131 SpecMine repos) & qualitative (18-repo LLM-as-a-judge) data + scripts
│   └── rq2_swebench_repair/           # RQ2: Low-effort Codex SWE-bench Verified data (20 issues × 3 GPT-5.6 tiers) + scripts
└── report/
    └── MAGE-KG_CS593_Final_Report.pdf # Final project report
```

## Reproducing Paper Results & Figures

Both evaluation scripts run offline directly on the included CSV/JSON datasets (requiring Python 3.10+, `numpy`, and `matplotlib`):

```bash
# Reproduce RQ1 summary statistics (Section 4.2) and Figure 3a–3c
python3 evaluation/rq1_sdd_comparison/scripts/reproduce_rq1.py

# Reproduce RQ2 Table 4 statistics (Section 4.3) and Figure 4a–4b
python3 evaluation/rq2_swebench_repair/scripts/reproduce_rq2.py
```

Generated figures are saved under `evaluation/rq1_sdd_comparison/plots/` and `evaluation/rq2_swebench_repair/plots/`.

## Running MAGE-KG

See [`mage-kg/README.md`](mage-kg/README.md) for local installation (`uv sync`), starting the local engine and MCP server, and connecting packaged skills and hooks to Codex, Claude Code, or Antigravity.
