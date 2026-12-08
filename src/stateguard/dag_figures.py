"""Figures for the Phase 2 DAG matrix, grouped by topology.

``analysis.py`` plots the Phase 1 paired matrix, whose rows have no topology
and only three policies. The Phase 2 suites add a topology per scenario and
two recovery policies, so the grouping that matters changes: the question is
no longer "which fault type propagated" but "does the extra bookkeeping of
state-aware replay pay off, and does that depend on the dependency shape".

Comparisons use the common valid cohort: a scenario/seed counts only when
every policy recorded a valid pair for it. Comparing a policy on cells its
rivals never completed would flatter whichever policy failed least often.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any, Iterable, Sequence

from .analysis import _pyplot

POLICY_ORDER = (
    "no_recovery",
    "full_restart",
    "always_verify",
    "dependency_only",
    "selective_recovery",
)

POLICY_LABELS = {
    "no_recovery": "no recovery",
    "full_restart": "full restart",
    "always_verify": "always verify",
    "dependency_only": "dependency-only",
    "selective_recovery": "state-aware",
}

POLICY_COLORS = {
    "no_recovery": "#9D9D9D",
    "full_restart": "#4C78A8",
    "always_verify": "#72B7B2",
    "dependency_only": "#F58518",
    "selective_recovery": "#54A24B",
}

TOPOLOGY_ORDER = ("chain", "fan_out", "diamond")

VERDICT_ORDER = ("consumed", "ignored", "corrected", "refused", "blocked")
VERDICT_COLORS = {
    "consumed": "#E45756",
    "ignored": "#4C78A8",
    "corrected": "#72B7B2",
    "refused": "#F58518",
    "blocked": "#9D9D9D",
}

BOOLEAN_FIELDS = frozenset({
    "pair_valid", "clean_success", "fault_success", "fault_exposed",
    "fault_consumed", "matches_expectation", "ignored_without_propagation",
    "plan_writes_identical", "final_state_identical", "oracle_passed",
    "external_update_preserved", "tool_fault",
})

NUMERIC_FIELDS = frozenset({
    "seed", "recovery_attempts", "recomputed_stages", "retained_results",
    "recovery_tool_actions", "recovery_latency_ms", "api_errors_clean",
    "api_errors_fault", "changed_state_keys", "affected_stages",
    "unauthorized_attempts", "unauthorized_commits",
    "committed_actions_clean", "committed_actions_fault",
    "inference_calls_clean", "inference_calls_fault", "model_calls_fault",
    "simulated_tokens_clean", "simulated_tokens_fault",
    "actual_tokens_clean", "actual_tokens_fault",
    "usage_missing_calls_clean", "usage_missing_calls_fault",
    "latency_ms_clean", "latency_ms_fault",
})


def _coerce(value: str, field: str) -> Any:
    if field in BOOLEAN_FIELDS:
        return value == "True"
    if field in NUMERIC_FIELDS:
        if value in ("", "None"):
            return None
        try:
            return float(value) if "." in value else int(value)
        except ValueError:
            return None
    return value


def read_rows(path: Path) -> list[dict[str, Any]]:
    """Read a Phase 2 summary.csv, restoring booleans and numbers."""
    with path.open(newline="", encoding="utf-8") as handle:
        raw = list(csv.DictReader(handle))
    return [{k: _coerce(v, k) for k, v in row.items()} for row in raw]


REQUIRED_FIELDS = frozenset({
    "scenario_id", "policy", "seed", "pair_valid", "topology",
})


def load_run(run_dirs: Path | Iterable[Path]) -> list[dict[str, Any]]:
    """Read every Phase 2 DAG summary.csv under the given directories.

    Sharded runs merge, and several run directories can be read together so a
    suite split one seed per directory still yields one matched cohort.

    A results tree also holds Phase 1 pairs and the single-question Phase 2
    exports, whose columns are unrelated. Those are skipped rather than read
    into a comparison they cannot answer; only the absence of ANY DAG summary
    is an error, because that means the caller named the wrong directory.
    """
    if isinstance(run_dirs, Path):
        run_dirs = [run_dirs]
    run_dirs = list(run_dirs)
    paths = sorted({p for d in run_dirs for p in d.rglob("summary.csv")})
    if not paths:
        raise FileNotFoundError(f"no summary.csv under {[str(d) for d in run_dirs]}")
    rows: list[dict[str, Any]] = []
    skipped: list[str] = []
    for path in paths:
        batch = read_rows(path)
        if batch and not REQUIRED_FIELDS <= batch[0].keys():
            skipped.append(str(path))
            continue
        rows.extend(batch)
    if not rows:
        raise FileNotFoundError(
            f"no Phase 2 DAG summary.csv under {[str(d) for d in run_dirs]}; "
            f"skipped {len(skipped)} file(s) with other columns"
        )
    return rows


def matched_rows(
    rows: Sequence[dict[str, Any]], cohort: str = "primary"
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Keep only cells every policy completed validly; report what was dropped."""
    selected = [r for r in rows if r.get("cohort", "primary") == cohort]
    policies = sorted({r["policy"] for r in selected})
    cells: dict[tuple[str, Any], dict[str, dict[str, Any]]] = {}
    for row in selected:
        cells.setdefault((row["scenario_id"], row["seed"]), {})[row["policy"]] = row

    kept, dropped = [], []
    for key, by_policy in cells.items():
        missing = [p for p in policies if p not in by_policy]
        invalid = {p: r["invalid_reason"] for p, r in by_policy.items() if not r["pair_valid"]}
        if missing or invalid:
            dropped.append({
                "scenario_id": key[0], "seed": key[1],
                "missing_policies": missing, "invalid": invalid,
            })
            continue
        kept.extend(by_policy.values())

    report = {
        "cohort": cohort,
        "policies": policies,
        "cells_seen": len(cells),
        "cells_matched": len(cells) - len(dropped),
        "cells_dropped": len(dropped),
        "dropped": dropped,
    }
    return kept, report


def token_field(rows: Sequence[dict[str, Any]]) -> str:
    """Real token counts when the run used a model, simulated units otherwise."""
    if any((r.get("actual_tokens_fault") or 0) > 0 for r in rows):
        return "actual_tokens_fault"
    return "simulated_tokens_fault"


def _by(rows: Sequence[dict[str, Any]], key: str, order: Sequence[str]) -> list[str]:
    seen = {str(r[key]) for r in rows}
    ordered = [v for v in order if v in seen]
    return ordered + sorted(seen - set(ordered))


def _cell(rows: Sequence[dict[str, Any]], topology: str, policy: str) -> list[dict[str, Any]]:
    return [r for r in rows if str(r["topology"]) == topology and r["policy"] == policy]


def _rate(rows: Sequence[dict[str, Any]], field: str) -> float:
    return sum(bool(r[field]) for r in rows) / len(rows) if rows else 0.0


def _mean(rows: Sequence[dict[str, Any]], field: str) -> float:
    values = [r[field] for r in rows if r.get(field) is not None]
    return sum(values) / len(values) if values else 0.0


def _style(ax, title: str, ylabel: str) -> None:
    ax.set_title(title)
    ax.set_ylabel(ylabel)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis="y", alpha=0.25)
    ax.set_axisbelow(True)


def _legend_below(ax, columns: int) -> None:
    """Five policies will not fit beside bars that reach the top of the axes."""
    ax.legend(frameon=False, fontsize=8, ncol=columns,
              loc="upper center", bbox_to_anchor=(0.5, -0.12))


def _save(plt, fig, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return path


def _grouped_bars(ax, rows, topologies, policies, value):
    width = 0.8 / max(len(policies), 1)
    for index, policy in enumerate(policies):
        offsets = [i - 0.4 + width * (index + 0.5) for i in range(len(topologies))]
        heights = [value(_cell(rows, t, policy)) for t in topologies]
        ax.bar(offsets, heights, width, label=POLICY_LABELS.get(policy, policy),
               color=POLICY_COLORS.get(policy, "#888888"))
    ax.set_xticks(range(len(topologies)))
    ax.set_xticklabels([t.replace("_", "-") for t in topologies])
    _legend_below(ax, min(len(policies), 5))


def plot_success_by_topology(rows, outdir: Path) -> Path:
    """The headline: does any policy's completion depend on the graph shape."""
    plt = _pyplot()
    topologies = _by(rows, "topology", TOPOLOGY_ORDER)
    policies = _by(rows, "policy", POLICY_ORDER)
    fig, ax = plt.subplots(figsize=(8, 4.2))
    _grouped_bars(ax, rows, topologies, policies, lambda c: _rate(c, "fault_success"))
    ax.set_ylim(0, 1.05)
    _style(ax, "Task completion after a fault, by topology", "completion rate")
    return _save(plt, fig, outdir / "success_by_topology.png")


def plot_cost_by_topology(rows, outdir: Path) -> Path:
    """Tokens and latency side by side; recovery is only worth its price here."""
    plt = _pyplot()
    topologies = _by(rows, "topology", TOPOLOGY_ORDER)
    policies = _by(rows, "policy", POLICY_ORDER)
    tokens = token_field(rows)

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.4))
    _grouped_bars(axes[0], rows, topologies, policies, lambda c: _mean(c, tokens))
    _style(axes[0], f"Mean fault-side tokens ({tokens.replace('_fault', '')})", "tokens")
    _grouped_bars(axes[1], rows, topologies, policies,
                  lambda c: _mean(c, "latency_ms_fault") / 1000)
    _style(axes[1], "Mean fault-side latency", "seconds")
    axes[1].get_legend().remove()
    return _save(plt, fig, outdir / "cost_by_topology.png")


def plot_recovery_work(rows, outdir: Path) -> Path:
    """What each policy recomputed against what it managed to keep."""
    plt = _pyplot()
    policies = _by(rows, "policy", POLICY_ORDER)
    positions = range(len(policies))
    width = 0.38
    recomputed = [_mean([r for r in rows if r["policy"] == p], "recomputed_stages")
                  for p in policies]
    retained = [_mean([r for r in rows if r["policy"] == p], "retained_results")
                for p in policies]

    fig, ax = plt.subplots(figsize=(8, 4.2))
    ax.bar([p - width / 2 for p in positions], recomputed, width,
           label="recomputed stages", color="#E45756")
    ax.bar([p + width / 2 for p in positions], retained, width,
           label="retained results", color="#54A24B")
    ax.set_xticks(list(positions))
    ax.set_xticklabels([POLICY_LABELS.get(p, p) for p in policies], fontsize=9)
    ax.legend(frameon=False)
    _style(ax, "Work recomputed against work kept", "stages / results")
    return _save(plt, fig, outdir / "recovery_work.png")


def plot_verdicts_by_topology(rows, outdir: Path) -> Path:
    """Where the injected value ended up, split by topology."""
    plt = _pyplot()
    topologies = _by(rows, "topology", TOPOLOGY_ORDER)
    policies = _by(rows, "policy", POLICY_ORDER)
    labels = [f"{t.replace('_', '-')}\n{POLICY_LABELS.get(p, p)}"
              for t in topologies for p in policies]
    groups = [_cell(rows, t, p) for t in topologies for p in policies]
    verdicts = [v for v in VERDICT_ORDER
                if any(r["propagation_verdict"] == v for r in rows)]

    fig, ax = plt.subplots(figsize=(11, 4.6))
    bottoms = [0.0] * len(groups)
    for verdict in verdicts:
        heights = [sum(r["propagation_verdict"] == verdict for r in g) for g in groups]
        ax.bar(range(len(groups)), heights, bottom=bottoms, label=verdict,
               color=VERDICT_COLORS.get(verdict, "#888888"))
        bottoms = [b + h for b, h in zip(bottoms, heights)]
    ax.set_xticks(range(len(groups)))
    ax.set_xticklabels(labels, fontsize=7)
    _legend_below(ax, len(verdicts))
    _style(ax, "Propagation verdict by topology and policy", "fault runs")
    return _save(plt, fig, outdir / "verdict_by_topology.png")


def plot_success_by_fault_type(rows, outdir: Path) -> Path:
    plt = _pyplot()
    types = sorted({str(r["fault_type"]) for r in rows})
    policies = _by(rows, "policy", POLICY_ORDER)
    width = 0.8 / max(len(policies), 1)

    fig, ax = plt.subplots(figsize=(8, 4.2))
    for index, policy in enumerate(policies):
        offsets = [i - 0.4 + width * (index + 0.5) for i in range(len(types))]
        heights = [
            _rate([r for r in rows
                   if str(r["fault_type"]) == t and r["policy"] == policy], "fault_success")
            for t in types
        ]
        ax.bar(offsets, heights, width, label=POLICY_LABELS.get(policy, policy),
               color=POLICY_COLORS.get(policy, "#888888"))
    ax.set_xticks(range(len(types)))
    ax.set_xticklabels(types)
    ax.set_ylim(0, 1.05)
    _legend_below(ax, min(len(policies), 5))
    _style(ax, "Task completion by fault type", "completion rate")
    return _save(plt, fig, outdir / "success_by_fault_type.png")


def build_summary(rows: Sequence[dict[str, Any]], report: dict[str, Any]) -> dict[str, Any]:
    """Numbers behind the figures, so a caption never has to be guessed."""
    tokens = token_field(rows)
    policies = _by(rows, "policy", POLICY_ORDER)
    topologies = _by(rows, "topology", TOPOLOGY_ORDER)

    def stats(subset: Sequence[dict[str, Any]]) -> dict[str, Any]:
        return {
            "runs": len(subset),
            "completed": sum(bool(r["fault_success"]) for r in subset),
            "completion_rate": round(_rate(subset, "fault_success"), 4),
            "mean_tokens": round(_mean(subset, tokens), 1),
            "mean_latency_s": round(_mean(subset, "latency_ms_fault") / 1000, 2),
            "mean_recomputed_stages": round(_mean(subset, "recomputed_stages"), 3),
            "mean_retained_results": round(_mean(subset, "retained_results"), 3),
            "unauthorized_commits": sum(int(r["unauthorized_commits"] or 0) for r in subset),
        }

    return {
        "token_field": tokens,
        "matched_cells": report["cells_matched"],
        "dropped_cells": report["cells_dropped"],
        "by_policy": {p: stats([r for r in rows if r["policy"] == p]) for p in policies},
        "by_topology_policy": {
            t: {p: stats(_cell(rows, t, p)) for p in policies} for t in topologies
        },
        "cohort_report": report,
    }


def render_markdown(summary: dict[str, Any]) -> str:
    lines = [
        "# Phase 2 DAG matrix",
        "",
        f"Matched cells: **{summary['matched_cells']}** "
        f"(dropped {summary['dropped_cells']}); cost column `{summary['token_field']}`.",
        "",
        "## By policy",
        "",
        "| Policy | Completed | Tokens | Latency (s) | Recomputed | Retained |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for policy, s in summary["by_policy"].items():
        lines.append(
            f"| {POLICY_LABELS.get(policy, policy)} | {s['completed']}/{s['runs']} | "
            f"{s['mean_tokens']} | {s['mean_latency_s']} | "
            f"{s['mean_recomputed_stages']} | {s['mean_retained_results']} |"
        )
    lines += ["", "## Completion by topology", "",
              "| Topology | " + " | ".join(
                  POLICY_LABELS.get(p, p) for p in summary["by_policy"]) + " |",
              "| --- " * (len(summary["by_policy"]) + 1) + "|"]
    for topology, per_policy in summary["by_topology_policy"].items():
        cells = " | ".join(
            f"{per_policy[p]['completed']}/{per_policy[p]['runs']}"
            for p in summary["by_policy"]
        )
        lines.append(f"| {topology.replace('_', '-')} | {cells} |")
    lines.append("")
    return "\n".join(lines)


def build_figures(rows: Sequence[dict[str, Any]], outdir: Path) -> list[Path]:
    if not rows:
        raise ValueError("no matched rows to plot")
    return [
        plot_success_by_topology(rows, outdir),
        plot_cost_by_topology(rows, outdir),
        plot_recovery_work(rows, outdir),
        plot_verdicts_by_topology(rows, outdir),
        plot_success_by_fault_type(rows, outdir),
    ]


def analyse(
    run_dirs: Path | Iterable[Path], outdir: Path,
    cohort: str = "primary", with_figures: bool = True,
) -> dict[str, Any]:
    rows, report = matched_rows(load_run(run_dirs), cohort=cohort)
    summary = build_summary(rows, report)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "dag-summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    (outdir / "dag-summary.md").write_text(render_markdown(summary), encoding="utf-8")
    if with_figures and rows:
        build_figures(rows, outdir / "figures")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, nargs="+",
                        help="Phase 2 run directories (searched recursively); "
                             "name one per seed to compare them as one cohort")
    parser.add_argument("--output", type=Path, help="defaults to the first input directory")
    parser.add_argument("--cohort", default="primary", choices=["primary", "diagnostic"])
    parser.add_argument("--no-figures", action="store_true")
    args = parser.parse_args()

    outdir = args.output or args.input[0]
    summary = analyse(args.input, outdir, cohort=args.cohort,
                      with_figures=not args.no_figures)
    print(render_markdown(summary))
    if summary["dropped_cells"]:
        print(f"dropped {summary['dropped_cells']} cell(s); see dag-summary.json")
    print("Saved:", outdir)


if __name__ == "__main__":
    main()
