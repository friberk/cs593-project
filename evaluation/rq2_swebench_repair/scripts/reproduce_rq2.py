#!/usr/bin/env python3
"""
Reproduce Table 4 metrics and Figure 4a-4b (Section 4.3, RQ2) from verified data.
Usage:
    python3 evaluation/rq2_swebench_repair/scripts/reproduce_rq2.py
"""

from pathlib import Path
import csv
import numpy as np
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PLOTS = ROOT / "plots"
PLOTS.mkdir(parents=True, exist_ok=True)

COLORS = {
    "mage": "#1D4ED8",
    "mage_dark": "#1E3A8A",
    "baseline": "#64748B",
    "grid": "#CBD5E1",
    "text": "#1E293B",
    "muted": "#475569",
    "green": "#15803D",
}


def apply_style():
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["Helvetica", "Arial", "DejaVu Sans"],
        "font.size": 8.0,
        "axes.labelsize": 8.0,
        "axes.labelcolor": COLORS["text"],
        "axes.edgecolor": COLORS["grid"],
        "axes.linewidth": 0.7,
        "xtick.color": COLORS["text"],
        "ytick.color": COLORS["text"],
        "text.color": COLORS["text"],
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "axes.spines.top": False,
        "axes.spines.right": False,
        "pdf.fonttype": 42,
        "text.parse_math": False,
    })


def main():
    apply_style()
    with (DATA / "attempts.csv").open() as f:
        attempts = list(csv.DictReader(f))
    with (DATA / "summary.csv").open() as f:
        summary = {r["model"]: r for r in csv.DictReader(f)}
    with (DATA / "stability.csv").open() as f:
        stability = list(csv.DictReader(f))[0]

    models = [("luna", "GPT-5.6 Luna"), ("terra", "GPT-5.6 Terra"), ("sol", "GPT-5.6 Sol")]
    print("=== RQ2 Table 4 Summary (20 SWE-bench Verified issues, Codex low effort) ===")
    rows = []
    for key, label in models:
        s = summary[key]
        b_pass = int(s["baseline"])
        m_pass = int(s["mage"])
        b_rows = [r for r in attempts if r["model"] == key and r["arm"] == "baseline"]
        m_rows = [r for r in attempts if r["model"] == key and r["arm"] == "mage"]
        b_sec = float(np.mean([float(r["seconds"]) for r in b_rows]))
        m_sec = float(np.mean([float(r["seconds"]) for r in m_rows]))
        b_tok = sum(int(r["input_tokens"]) + int(r["output_tokens"]) for r in b_rows) / b_pass / 1e3
        m_tok = sum(int(r["input_tokens"]) + int(r["output_tokens"]) for r in m_rows) / m_pass / 1e3
        drop = 100.0 * (b_tok - m_tok) / b_tok
        rows.append((label, 100.0 * b_pass / 20.0, 100.0 * m_pass / 20.0, float(s["gain_pp"]), b_tok, m_tok, drop))
        print(f"{label:14s}: {b_pass:2d}/20 -> {m_pass:2d}/20 ({s['wins']}W/{s['losses']}L, +{float(s['gain_pp']):.0f} pp, p={float(s['paired_p']):.3f}) | time {b_sec:.1f}s -> {m_sec:.1f}s | tok/fix {b_tok:.1f}k -> {m_tok:.1f}k (-{drop:.0f}%)")

    b_all = [r for r in attempts if r["arm"] == "baseline"]
    m_all = [r for r in attempts if r["arm"] == "mage"]
    b_p_tot = sum(int(r["pass"]) for r in b_all)
    m_p_tot = sum(int(r["pass"]) for r in m_all)
    b_ed = sum(int(r["edited_all"]) for r in b_all)
    m_ed = sum(int(r["edited_all"]) for r in m_all)
    b_t_tot = sum(int(r["input_tokens"]) + int(r["output_tokens"]) for r in b_all) / b_p_tot / 1e3
    m_t_tot = sum(int(r["input_tokens"]) + int(r["output_tokens"]) for r in m_all) / m_p_tot / 1e3
    print(f"All Tiers     : {b_p_tot}/60 ({100*b_p_tot/60:.1f}%) -> {m_p_tot}/60 ({100*m_p_tot/60:.1f}%) | tok/fix {b_t_tot:.1f}k -> {m_t_tot:.1f}k (-{100*(b_t_tot-m_t_tot)/b_t_tot:.0f}%)")
    print(f"Target-file edits: Baseline {b_ed}/60 ({100*b_ed/60:.0f}%) -> MAGE-KG {m_ed}/60 ({100*m_ed/60:.0f}%)")
    print(f"Leave-one-out stability: strict order + positive gains in {stability['primary_loo']}/20; decreasing gains in {stability['gain_order_loo']}/20")

    # --- Figure 4a: Pass rate ---
    x = np.arange(3)
    w = 0.34
    fig, ax = plt.subplots(figsize=(3.2, 1.9))
    b1 = ax.bar(x - w / 2, [r[1] for r in rows], width=w, color=COLORS["baseline"], label="Baseline")
    b2 = ax.bar(x + w / 2, [r[2] for r in rows], width=w, color=COLORS["mage"], label="MAGE-KG")
    for bar1, bar2, r in zip(b1, b2, rows):
        ax.text(bar1.get_x() + bar1.get_width() / 2, bar1.get_height() + 2, f"{bar1.get_height():.0f}%", ha="center", va="bottom", fontsize=7.0, color=COLORS["muted"])
        ax.text(bar2.get_x() + bar2.get_width() / 2, bar2.get_height() + 2, f"{bar2.get_height():.0f}%", ha="center", va="bottom", fontsize=7.2, fontweight="bold", color=COLORS["mage_dark"])
        ax.text(bar2.get_x() + bar2.get_width() / 2, bar2.get_height() + 12, f"+{r[3]:.0f} pp", ha="center", va="bottom", fontsize=6.7, fontweight="bold", color=COLORS["green"])
    ax.set_xticks(x)
    ax.set_xticklabels([r[0] for r in rows])
    ax.set_ylim(0, 88)
    ax.set_ylabel("Pass rate (n = 20 issues)")
    ax.grid(axis="y", linestyle=":", alpha=0.7, color=COLORS["grid"])
    ax.set_axisbelow(True)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.16), ncol=2, frameon=False)
    fig.savefig(PLOTS / "rq2_pass_rate.pdf", bbox_inches="tight")
    plt.close(fig)

    # --- Figure 4b: Tokens per resolved task ---
    fig, ax = plt.subplots(figsize=(3.2, 1.9))
    b1 = ax.bar(x - w / 2, [r[4] for r in rows], width=w, color=COLORS["baseline"], label="Baseline")
    b2 = ax.bar(x + w / 2, [r[5] for r in rows], width=w, color=COLORS["mage"], label="MAGE-KG")
    for bar1, bar2, r in zip(b1, b2, rows):
        ax.text(bar1.get_x() + bar1.get_width() / 2, bar1.get_height() + 4.5, f"{bar1.get_height():.0f}k", ha="center", va="bottom", fontsize=7.0, color=COLORS["muted"])
        ax.text(bar2.get_x() + bar2.get_width() / 2, bar2.get_height() + 4.5, f"{bar2.get_height():.0f}k", ha="center", va="bottom", fontsize=7.2, fontweight="bold", color=COLORS["mage_dark"])
        ax.text(bar2.get_x() + bar2.get_width() / 2, bar2.get_height() + 25, f"-{r[6]:.0f}%", ha="center", va="bottom", fontsize=6.7, fontweight="bold", color=COLORS["green"])
    ax.set_xticks(x)
    ax.set_xticklabels([r[0] for r in rows])
    ax.set_ylim(0, 218)
    ax.set_ylabel("Tokens per resolved task")
    ax.grid(axis="y", linestyle=":", alpha=0.7, color=COLORS["grid"])
    ax.set_axisbelow(True)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.16), ncol=2, frameon=False)
    fig.savefig(PLOTS / "rq2_tokens_per_fix.pdf", bbox_inches="tight")
    plt.close(fig)
    print(f"\nSaved RQ2 figures to {PLOTS}")


if __name__ == "__main__":
    main()
