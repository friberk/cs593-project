#!/usr/bin/env python3
"""
Reproduce all RQ1 summary statistics (Section 4.2) and Figure 3a-3c from verified data.
Usage:
    python3 evaluation/rq1_sdd_comparison/scripts/reproduce_rq1.py
"""

from pathlib import Path
import csv
import json
import numpy as np
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PLOTS = ROOT / "plots"
PLOTS.mkdir(parents=True, exist_ok=True)

ASSUMED_OUTPUT_FRACTION = 0.017
COLORS = {
    "mage": "#1D4ED8",
    "mage_dark": "#1E3A8A",
    "mage_pale": "#DBEAFE",
    "sdd": "#64748B",
    "grid": "#CBD5E1",
    "text": "#1E293B",
    "muted": "#475569",
}


def apply_style():
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["Helvetica", "Arial", "DejaVu Sans"],
        "font.size": 8.0,
        "axes.titlesize": 8.6,
        "axes.titleweight": "bold",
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
    with (DATA / "sdd_metrics.csv").open() as f:
        sdd_rows = list(csv.DictReader(f))
    with (DATA / "overall.csv").open() as f:
        mage_rows = list(csv.DictReader(f))
    with (DATA / "prices.json").open() as f:
        prices = json.load(f)["gpt-6-luna"]
    qual_rows = json.loads((DATA / "rq1_qualitative_sdd_vs_mage.json").read_text())

    # --- Quantitative metrics ---
    sdd_code = 100.0 * np.mean([float(r["share_of_code_named"]) for r in sdd_rows])
    sdd_code_spec = 100.0 * np.mean([float(r["share_of_code_named_by_specs"]) for r in sdd_rows])
    sdd_tests = 100.0 * np.mean([float(r["share_of_tests_named"]) for r in sdd_rows if r.get("share_of_tests_named")])
    sdd_valid = 100.0 * (1.0 - np.mean([float(r["source_paths_missing"]) for r in sdd_rows if r.get("source_paths_missing")]))

    mage_code = 100.0 * np.mean([float(r["model_share"]) for r in mage_rows])
    mage_tests = 100.0 * np.mean([float(r["test_files_tied"]) / float(r["test_files"]) for r in mage_rows if float(r["test_files"]) > 0])
    tot_q = sum(int(r["quotes_checked"]) for r in mage_rows)
    tot_inv = sum(int(r["quotes_invalid"]) for r in mage_rows)
    mage_valid = 100.0 * (tot_q - tot_inv) / tot_q
    mage_formal = 100.0 * np.mean([float(r["ways_in_specified"]) / float(r["ways_in"]) for r in mage_rows if float(r["ways_in"]) > 0])
    tot_ways = sum(int(r["ways_in"]) for r in mage_rows)
    tot_ways_spec = sum(int(r["ways_in_specified"]) for r in mage_rows)
    holds = sum(int(r["verdicts_holds"]) for r in mage_rows)
    violated = sum(int(r["verdicts_violated"]) for r in mage_rows)
    unchecked = sum(int(r["verdicts_unchecked"]) for r in mage_rows)

    in_p = prices["input_cost_per_token"] * 1e6
    out_p = prices["output_cost_per_token"] * 1e6
    all_min = np.array([float(r["seconds"]) / 60.0 for r in mage_rows])
    all_tok = np.array([float(r["tokens_m"]) for r in mage_rows])
    all_usd = np.array([t * ((1.0 - ASSUMED_OUTPUT_FRACTION) * in_p + ASSUMED_OUTPUT_FRACTION * out_p) for t in all_tok])

    print("=== RQ1 Quantitative Summary ===")
    print(f"SpecMine SDD (n={len(sdd_rows)}): source={sdd_code:.1f}% (spec.md={sdd_code_spec:.1f}%), tests={sdd_tests:.1f}%, valid_links={sdd_valid:.1f}%, formal=0.0%")
    print(f"MAGE-KG      (n={len(mage_rows)}): source={mage_code:.1f}%, tests={mage_tests:.1f}%, valid_links={mage_valid:.1f}% ({tot_q - tot_inv}/{tot_q}), formal={mage_formal:.1f}% ({tot_ways_spec}/{tot_ways})")
    print(f"TLC Verdicts: {holds} holds, {violated} violated, {unchecked} unchecked")
    print(f"Derivation Time (min): mean={np.mean(all_min):.1f}, median={np.median(all_min):.1f}")
    print(f"Tokens (M):            mean={np.mean(all_tok):.1f}, median={np.median(all_tok):.1f}")
    print(f"API Cost (USD):        mean=${np.mean(all_usd):.2f}, median=${np.median(all_usd):.2f}")

    # --- Qualitative metrics ---
    dims = [
        ("Traceability", "traceability"),
        ("Architecture", "architecture"),
        ("Usefulness", "actionability"),
        ("Verifiability", "verifiability"),
        ("Behavior", "behavior"),
    ]
    sdd_overall = float(np.mean([np.mean([r[f"sdd_{k}"] for _, k in dims]) for r in qual_rows]))
    mage_overall = float(np.mean([np.mean([r[f"mage_{k}"] for _, k in dims]) for r in qual_rows]))
    wins = sum(1 for r in qual_rows if r["overall_winner"] == "MAGE")
    print("\n=== RQ1 Qualitative LLM-as-a-Judge Summary (n=18) ===")
    print(f"Overall Mean: SDD={sdd_overall:.2f} vs. MAGE-KG={mage_overall:.2f} (MAGE wins {wins}/{len(qual_rows)})")
    for label, key in dims:
        sm = float(np.mean([r[f"sdd_{key}"] for r in qual_rows]))
        mm = float(np.mean([r[f"mage_{key}"] for r in qual_rows]))
        print(f"  {label:14s}: SDD={sm:.2f} vs. MAGE-KG={mm:.2f}")

    # --- Generate Figure 3a ---
    fig, ax = plt.subplots(figsize=(3.4, 2.3))
    x = np.arange(4)
    w = 0.36
    b1 = ax.bar(x - w / 2, [sdd_code, sdd_tests, sdd_valid, 0.0], width=w, color=COLORS["sdd"], label=f"SDD (n={len(sdd_rows)})")
    b2 = ax.bar(x + w / 2, [mage_code, mage_tests, mage_valid, mage_formal], width=w, color=COLORS["mage"], label=f"MAGE-KG (n={len(mage_rows)})")
    for b in b1:
        ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 2, f"{b.get_height():.0f}%", ha="center", va="bottom", fontsize=7.2, color=COLORS["muted"])
    for b in b2:
        ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 2, f"{b.get_height():.0f}%", ha="center", va="bottom", fontsize=7.4, fontweight="bold", color=COLORS["mage_dark"])
    ax.set_xticks(x)
    ax.set_xticklabels(["Source\nCov.", "Test\nLinks", "Valid\nLinks", "Formal\nSpecs"])
    ax.set_ylim(0, 115)
    ax.set_ylabel("Mean across repos (%)")
    ax.grid(axis="y", linestyle=":", alpha=0.7, color=COLORS["grid"])
    ax.set_axisbelow(True)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.15), ncol=2, frameon=False)
    fig.savefig(PLOTS / "rq1_sdd_vs_mage.pdf", bbox_inches="tight")
    plt.close(fig)

    # --- Generate Figure 3b ---
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(3.4, 2.4))
    fig.subplots_adjust(hspace=0.95)
    rng = np.random.default_rng(7)
    for ax, vals, title, stat, xlim, xticks, xlbls in [
        (ax1, all_min, "Time (min)", f"Mean {np.mean(all_min):.1f} | Med {np.median(all_min):.0f}", (0, 128), [0, 30, 60, 90, 120], None),
        (ax2, all_usd, "Cost (USD)", f"Mean ${np.mean(all_usd):.2f} | Med ${np.median(all_usd):.2f}", (0, 10.2), [0, 2, 4, 6, 8, 10], ["$0", "$2", "$4", "$6", "$8", "$10"]),
    ]:
        ax.boxplot(vals, orientation="horizontal", positions=[0], widths=0.42, patch_artist=True, showfliers=False,
                   boxprops=dict(facecolor=COLORS["mage_pale"], edgecolor=COLORS["mage"]),
                   medianprops=dict(color=COLORS["mage_dark"], linewidth=1.6),
                   whiskerprops=dict(color=COLORS["sdd"]), capprops=dict(color=COLORS["sdd"]))
        ax.scatter(vals, rng.uniform(-0.12, 0.12, size=len(vals)), color=COLORS["mage"], alpha=0.58, s=16, zorder=3)
        ax.scatter([float(np.mean(vals))], [0], marker="D", s=30, color=COLORS["mage_dark"], zorder=5)
        ax.text(xlim[0], 0.44, title, ha="left", va="bottom", fontsize=7.5, fontweight="bold")
        ax.text(xlim[1], 0.44, stat, ha="right", va="bottom", fontsize=7.0, fontweight="bold", color=COLORS["mage_dark"])
        ax.set_yticks([])
        ax.set_ylim(-0.34, 0.52)
        ax.set_xlim(*xlim)
        ax.set_xticks(xticks)
        if xlbls:
            ax.set_xticklabels(xlbls)
        ax.spines["left"].set_visible(False)
        ax.grid(axis="x", linestyle=":", alpha=0.7, color=COLORS["grid"])
    ax2.set_xlabel("Per repository (gpt-6-luna)")
    fig.savefig(PLOTS / "rq1_cost_and_time.pdf", bbox_inches="tight")
    plt.close(fig)

    # --- Generate Figure 3c ---
    labels = ["Overall"] + [d[0] for d in dims]
    sdd_m = [sdd_overall] + [float(np.mean([r[f"sdd_{k}"] for r in qual_rows])) for _, k in dims]
    mage_m = [mage_overall] + [float(np.mean([r[f"mage_{k}"] for r in qual_rows])) for _, k in dims]
    fig, ax = plt.subplots(figsize=(3.4, 2.4))
    y = np.array([5.45, 4.0, 3.0, 2.0, 1.0, 0.0])
    h = 0.36
    ax.barh(y + h / 2, mage_m, height=h, color=COLORS["mage"], label="MAGE-KG")
    ax.barh(y - h / 2, sdd_m, height=h, color=COLORS["sdd"], label="SDD Specs")
    for yi, m, s in zip(y, mage_m, sdd_m):
        ax.text(m + 0.08, yi + h / 2, f"{m:.2f}", va="center", fontsize=7.0, fontweight="bold", color=COLORS["mage_dark"])
        ax.text(s + 0.08, yi - h / 2, f"{s:.2f}", va="center", fontsize=6.9, color=COLORS["muted"])
    ax.axhline(4.72, color=COLORS["grid"], linestyle="--", linewidth=0.8)
    ax.set_yticks(y)
    ax.set_yticklabels(labels)
    ax.get_yticklabels()[0].set_fontweight("bold")
    ax.set_xlim(0, 5.7)
    ax.set_xticks([1, 2, 3, 4, 5])
    ax.set_xlabel("LLM-as-a-judge score (1-5 scale)")
    ax.grid(axis="x", linestyle=":", alpha=0.7, color=COLORS["grid"])
    ax.legend(loc="upper center", bbox_to_anchor=(0.48, 1.15), ncol=2, frameon=False)
    fig.savefig(PLOTS / "rq1_qualitative_judge.pdf", bbox_inches="tight")
    plt.close(fig)
    print(f"\nSaved RQ1 figures to {PLOTS}")


if __name__ == "__main__":
    main()
