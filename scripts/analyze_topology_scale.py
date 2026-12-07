"""Reproduce the scaling report from saved CSVs, manifests and execution traces.

No inference is performed. Impact sets use the suite's pre-run closed-form
oracle, never the recovery implementation or its dependency traversal.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
import statistics
from collections import defaultdict
from pathlib import Path

from summarize_dag import aggregate

LABELS = {"no_recovery": "No recovery", "full_restart": "Full restart",
          "always_verify": "Always verify", "dependency_only": "Dependency-only",
          "selective_recovery": "State-aware selective"}
COLORS = ["#777777", "#C05A45", "#D19B28", "#4B78A4", "#178477"]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def matched_rows(rows, policies):
    groups = defaultdict(dict)
    for row in rows:
        key = row["scenario_id"], row["seed"]
        if row["policy"] in groups[key]:
            raise ValueError(f"duplicate policy: {key}")
        groups[key][row["policy"]] = row
    return [r for bucket in groups.values()
            if set(bucket) == set(policies) and all(r["pair_valid"] == "True" for r in bucket.values())
            for r in bucket.values()]


def failure_evidence(root, row):
    folder = root / "pairs" / row["scenario_id"] / row["seed"] / row["policy"]
    wrapped = read_json(folder / "fault-trace.json")
    name = ("fault-restart-trace.json" if row["policy"] == "full_restart"
            else "fault-recovery-1-trace.json")
    trace = read_json(folder / name) if (folder / name).exists() else wrapped["trace"]
    previous = None
    deviations = []
    for result in trace["results"]:
        if result["agent_id"].startswith("handoff-") and previous:
            if result["content"] != previous["content"]:
                deviations.append({"agent": result["agent_id"],
                                   "parent_agent": previous["agent_id"],
                                   "parent_content": previous["content"],
                                   "observed_content": result["content"]})
        previous = result
    return {"scenario_id": row["scenario_id"], "seed": int(row["seed"]),
            "policy": row["policy"], "trace_path": str((folder / name).relative_to(root))
            if (folder / name).exists() else str((folder / "fault-trace.json").relative_to(root)),
            "recovery_status": row["recovery_status"], "checker": trace["checker"],
            "handoff_deviations": deviations,
            "failed_verifications": [v for v in trace.get("verification_events", [])
                                     if not v["valid"]],
            "results": [{k: r[k] for k in ("agent_id", "status", "content")}
                        for r in trace["results"]]}


def audit_reuse(root, rows, scenarios):
    audits = []
    for row in rows:
        if row["policy"] not in ("dependency_only", "selective_recovery"):
            continue
        scenario = scenarios[row["scenario_id"]]
        if scenario["external_updates"]:
            raise ValueError("This offline audit is scoped to no-external-update suite A")
        folder = root / "pairs" / row["scenario_id"] / row["seed"] / row["policy"]
        wrapped = read_json(folder / "fault-trace.json")
        decision = wrapped.get("recovery_decision") or {}
        oracle = scenario["oracle"]
        errors = []
        for actual, expected in (("recomputed_agents", "recomputed"), ("reused_agents", "reused")):
            if sorted(decision.get(actual, [])) != sorted(oracle[expected]):
                errors.append(f"{actual} differs from frozen oracle")
        originals = {r["result_id"]: r for r in wrapped["trace"]["results"]}
        attempts = wrapped.get("recovery_attempts", [])
        recovered = {r["result_id"]: r for a in attempts for r in a["results"]}
        mapping = decision.get("reused_from", {})
        if len(mapping) != len(oracle["reused"]):
            errors.append("missing reused-result provenance")
        checked_reads = 0
        with sqlite3.connect(f"{(folder / 'fault.sqlite3').resolve().as_uri()}?mode=ro", uri=True) as db:
            fields = {k: (json.loads(v), version) for k, v, version in
                      db.execute("SELECT key, value_json, version FROM fields")}
        for new_id, old_id in mapping.items():
            old, new = originals.get(old_id), recovered.get(new_id)
            if old is None or new is None:
                errors.append("reused result missing from trace")
                continue
            if old["content"] != new["content"] or old["read_set"] != new["read_set"]:
                errors.append(f"content/read-set changed: {old['agent_id']}")
            if old["status"] != "ok" or new["status"] != "ok":
                errors.append(f"non-ok result reused: {old['agent_id']}")
            for key, version in old["read_set"].items():
                checked_reads += 1
                if key not in fields or fields[key][1] != version:
                    errors.append(f"stale reused read: {old['agent_id']}/{key}")
        audits.append({"scenario_id": row["scenario_id"], "seed": int(row["seed"]),
                       "policy": row["policy"], "impact_sets_and_reuse_pass": not errors,
                       "reused_results_checked": len(mapping), "read_versions_checked": checked_reads,
                       "final_task_success": row["fault_success"] == "True", "errors": errors})
    return {"scope": "Matched pairs, two selective methods; frozen impact sets, exact reused content/read-sets and final SQLite read versions. No external state updates. Final task success is separate; not a general proof of semantic validity.",
            "checked_pairs": len(audits), "passed_pairs": sum(a["impact_sets_and_reuse_pass"] for a in audits),
            "reused_results_checked": sum(a["reused_results_checked"] for a in audits),
            "read_versions_checked": sum(a["read_versions_checked"] for a in audits), "pairs": audits}


def plots(rows, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False,
                         "pdf.fonttype": 42})
    for metric, label, name in [("actual_tokens_fault", "Fault-run tokens", "tokens"),
                                ("latency_ms_fault", "Fault-run seconds", "latency"),
                                ("recomputed_stages", "Post-fault recomputed stages", "recomputed")]:
        fig, axes = plt.subplots(1, 2, figsize=(9, 3.5), sharex=True, sharey=True)
        for ax, family in zip(axes, ("chain", "fanout")):
            for (policy, title), color in zip(LABELS.items(), COLORS):
                xs, ys, sd = [], [], []
                for size in (4, 6, 8, 10, 12):
                    selected = [r for r in rows if r["topology"] == f"scale-{family}-{size}" and r["policy"] == policy]
                    values = [float(r[metric]) / (1000 if metric == "latency_ms_fault" else 1) for r in selected]
                    xs.append(size); ys.append(statistics.mean(values)); sd.append(statistics.stdev(values))
                # SD describes mixed fault-root/repetition observations, not a confidence interval.
                ax.errorbar(xs, ys, yerr=sd, marker="o", markersize=3, linewidth=1.5,
                            capsize=2, color=color, label=title)
            ax.set_title("Chain" if family == "chain" else "Fan-out")
            ax.set_xticks([4, 6, 8, 10, 12]); ax.set_xlabel("Model agents (including Planner)")
            ax.grid(axis="y", alpha=.2)
        axes[0].set_ylim(bottom=0)
        axes[0].set_ylabel(label)
        handles, labels = axes[0].get_legend_handles_labels()
        fig.legend(handles, labels, loc="lower center", ncol=3, frameon=False, fontsize=9)
        fig.tight_layout(rect=(0, .18, 1, 1))
        for ext in ("png", "pdf"):
            fig.savefig(out / f"scale_{name}.{ext}", dpi=180, bbox_inches="tight")
        plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root, out = args.input, args.output
    out.mkdir(parents=True, exist_ok=True)
    report = aggregate([root])
    manifest = read_json(root / "manifest.json")
    rows = list(csv.DictReader((root / "summary.csv").open(encoding="utf-8", newline="")))
    matched = matched_rows(rows, manifest["policies"])
    if len(matched) != report["matched_policy_pairs"]:
        raise ValueError("matched cohort disagrees with existing aggregator")
    audit = audit_reuse(root, matched, {s["id"]: s for s in manifest["scenarios"]})
    failures = [failure_evidence(root, r) for r in matched
                if r["policy"] != "no_recovery" and r["fault_success"] == "False"]
    def dump(name, value):
        (out / name).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    dump("aggregate.json", report); dump("offline_reuse_audit.json", audit)
    dump("failure_evidence.json", failures)
    provider_errors = []
    for row in rows:
        if row["pair_valid"] == "True":
            continue
        folder = root / "pairs" / row["scenario_id"] / row["seed"] / row["policy"]
        errors = []
        for path in sorted(folder.glob("*trace.json")):
            trace = read_json(path)
            trace = trace.get("trace", trace)
            for call in trace.get("model_calls", []):
                if call.get("error"):
                    errors.append({"trace_path": str(path.relative_to(root)),
                                   "agent_id": call.get("agent_id"), "error": call["error"]})
        provider_errors.append({"scenario_id": row["scenario_id"], "seed": int(row["seed"]),
                                "policy": row["policy"], "invalid_reason": row["invalid_reason"],
                                "model_errors": errors})
    dump("provider_error_evidence.json", provider_errors)
    breakdown = []
    for topology_policy, summary in report["by_topology_policy"].items():
        topology, policy = topology_policy.split("/")
        breakdown.append({"topology": topology, "policy": policy, **summary})
    with (out / "by_topology_policy.csv").open("w", newline="", encoding="utf-8") as f:
        # Omit nested status counts from the flat table.
        fields = [k for k in breakdown[0] if k != "recovery_status_counts"]
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader(); writer.writerows(breakdown)
    dump("source_checksums.json", {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                                   for name in ("summary.csv", "manifest.json", "comparison.json", "run_status.json")})
    plots(matched, out)
    print(f"{len(matched)} matched policy pairs; offline audit {audit['passed_pairs']}/{audit['checked_pairs']}; {len(failures)} matched recovery/verification failures")


if __name__ == "__main__":
    main()
