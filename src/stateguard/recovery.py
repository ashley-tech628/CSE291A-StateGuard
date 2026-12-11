"""State-aware selective replay against the original versioned SQLite store."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from time import perf_counter
from typing import Any, Literal

from .checker import CheckResult, check_final_state
from .recovery_assessment import RecoveryAssessment, assess_recovery
from .schemas import AgentResult
from .state import StateStore
from .workflow import AttemptTrace, DeploymentTask, WorkflowRunner


@dataclass(frozen=True)
class RecoveryResult:
    status: Literal["complete", "partial", "blocked"]
    reason: str | None
    assessment: RecoveryAssessment
    recomputed_agents: tuple[str, ...]
    reused_agents: tuple[str, ...]
    reused_from: dict[str, str]
    preserved_external_keys: tuple[str, ...]
    trace: AttemptTrace
    check: CheckResult
    reuse_scope: Literal["provenance", "none"] = "provenance"

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "assessment": self.assessment.as_dict(),
            "recomputed_agents": list(self.recomputed_agents),
            "reused_agents": list(self.reused_agents),
            "reused_from": self.reused_from,
            "preserved_external_keys": list(self.preserved_external_keys),
            "reuse_scope": self.reuse_scope,
            "checker": self.check.as_dict(),
        }


def recover_selectively(
    *, task: DeploymentTask, db_path: Path, initial: AttemptTrace,
    faulty_result_id: str, model_adapter: Any = None,
    mode: Literal["dependency_only", "state_aware"] = "state_aware",
    topology: str | None = None,
    reuse_scope: Literal["provenance", "none"] = "provenance",
) -> RecoveryResult:
    """Recompute invalid results and conditionally repair controlled state.

    A same-field later write, missing provenance, or irreversible action blocks
    automatic replay. This intentionally favors preserving external changes
    over forcing a task-successful final snapshot.
    """
    started = perf_counter()
    store = StateStore(db_path)
    if mode not in ("dependency_only", "state_aware"):
        raise ValueError(f"unknown recovery mode: {mode}")
    if reuse_scope not in ("provenance", "none"):
        raise ValueError(f"unknown reuse scope: {reuse_scope}")
    recovery_id = f"{initial.attempt_id}-{mode}-recovery"
    if topology is None:
        runner_type = WorkflowRunner
    else:
        from .dag_workflow import DAGWorkflowRunner
        runner_type = DAGWorkflowRunner
    runner = runner_type(
        task=task, fault="none",
        policy="dependency_only" if mode == "dependency_only" else "selective_recovery",
        db_path=db_path,
        attempt_id=recovery_id, seed=0, model_adapter=model_adapter,
        external_updates=(),
        **({"topology": topology} if topology is not None else {}),
    )
    runner._store = store
    recomputed: list[str] = []
    reused: list[str] = []
    reused_from: dict[str, str] = {}
    reason: str | None = None
    try:
        original = store.trace(initial.attempt_id)
        assessment = assess_recovery(
            store=store, trace=original, faulty_result_id=faulty_result_id,
            mode=mode,
        )
        reusable_ids = (set(assessment.reusable_result_ids)
                        if reuse_scope == "provenance" else set())
        preserved_keys = (
            {event.key for event in original.events
             if event.actor != "executor" and event.key == "api.replicas"}
            if topology is not None and mode == "state_aware" else set()
        )
        # A later administrator scale can remain authoritative: the deployment
        # goal constrains total CPU, not an exact replica count. Other conflicts
        # still block; provenance or irreversible-effect problems are never
        # waived by this exception.
        compatible_admin_conflict = bool(
            preserved_keys and assessment.conflicting_keys
            and set(assessment.conflicting_keys) <= preserved_keys
            and not assessment.irreversible_action_ids
            and all(issue.startswith("unobserved read version:")
                    for issue in assessment.provenance_issues)
        )
        if not assessment.preflight_passed and not compatible_admin_conflict:
            reason = (
                "recovery preflight blocked: "
                f"conflicts={assessment.conflicting_keys}, "
                f"irreversible={assessment.irreversible_action_ids}, "
                f"provenance={assessment.provenance_issues}"
            )
        else:
            if preserved_keys and (
                store.read("api.replicas").value + store.read("worker.replicas").value
                > store.read("resources.cpu_budget").value
            ):
                reason = "administrator scale exceeds current CPU budget"
            # Capture versions before any model call. A concurrent write during
            # planning will fail the expected-version check in the tool layer.
            expected = {
                key: store.read(key).version for key in runner.ALLOWED_WRITE_KEYS
            }
            prior_by_agent = {
                result.agent_id: result for result in original.results
                if result.agent_id in ("config", "dependency", "resource")
            }
            analysis = None
            if reason is None and topology is not None:
                from .dag_workflow import get_topology
                prior_by_agent = {result.agent_id: result for result in original.results
                                  if result.agent_id in get_topology(topology)}
                analysis = runner.replay_analysis(
                    store, prior=prior_by_agent,
                    reusable=reusable_ids,
                )
                for name in get_topology(topology):
                    if name == "planner":
                        break
                    result = next((r for r in runner.trace.results
                                   if r["agent_id"] == name), None)
                    if result is None:
                        continue
                    if "-reused-" in result["result_id"]:
                        reused.append(name)
                        reused_from[result["result_id"]] = prior_by_agent[name].result_id
                    else:
                        recomputed.append(name)
            elif reason is None:
                analysis = {}
                for name in ("config", "dependency", "resource"):
                    prior = prior_by_agent.get(name)
                    if prior is not None and prior.result_id in reusable_ids:
                        copied = replace(
                            prior, run_id=recovery_id,
                            result_id=f"{recovery_id}-reused-{name}",
                            tokens=0, latency_ms=0.0,
                        )
                        analysis[name] = runner._record_result(copied)
                        reused.append(name)
                        reused_from[copied.result_id] = prior.result_id
                    else:
                        if name == "config":
                            analysis[name] = runner._config_agent(store)
                        elif name == "dependency":
                            analysis[name] = runner._dependency_agent(store)
                        else:
                            analysis[name] = runner._resource_agent(store)
                        recomputed.append(name)
            if reason is None and (
                analysis is None or any(result.status != "ok" for result in analysis.values())
            ):
                reason = "analysis recomputation did not produce valid results"
            if reason is None:
                plan = runner._plan(analysis)
                recomputed.append("planner")
                if plan.status != "ok":
                    reason = "planner recomputation failed"
                else:
                    if preserved_keys:
                        filtered = [write for write in plan.content["writes"]
                                    if write["key"] not in preserved_keys]
                        if len(filtered) != len(plan.content["writes"]):
                            plan = runner._record_result(AgentResult(
                                run_id=recovery_id,
                                result_id=f"{recovery_id}-preserve-admin-scale",
                                agent_id="recovery_filter",
                                parent_result_ids=(plan.result_id,),
                                read_set={key: store.read(key).version
                                          for key in preserved_keys},
                                content={**plan.content, "writes": filtered},
                            ))
                    runner._execute(
                        store, plan, expected_versions=expected, skip_equal=True,
                    )
                    reason = runner.trace.execution_blocked

        runner.trace.execution_blocked = reason
        runner._finish(store, started)
        check = check_final_state(
            task=task, state=runner.trace.final_state,
            actions=(*initial.actions, *runner.trace.actions),
            events=(*initial.events, *runner.trace.events),
            plan_completed=reason is None and any(
                item["agent_id"] == "planner" and item["status"] == "ok"
                for item in runner.trace.results
            ),
            execution_blocked=reason,
        )
        runner.trace.checker = check.as_dict()
        if not check.success:
            status = "blocked"
            reason = reason or "final task or safety checker failed"
        elif assessment.irreversible_action_ids:
            status = "partial"
            reason = "irreversible affected action remains"
        else:
            status = "complete"
        return RecoveryResult(
            status=status, reason=reason, assessment=assessment,
            recomputed_agents=tuple(recomputed), reused_agents=tuple(reused),
            reused_from=reused_from,
            preserved_external_keys=tuple(sorted(preserved_keys)),
            trace=runner.trace, check=check, reuse_scope=reuse_scope,
        )
    finally:
        runner._store = None
        store.close()
