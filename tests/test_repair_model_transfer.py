from pathlib import Path

from scripts.analyze_repair_model_transfer import MODELS, _cross_model_effect
from scripts.build_repair_transfer_suite import build


def test_repair_suite_uses_every_repair_scenario_without_deployments():
    source = Path("workloads/phase2_dag_main.json")
    suite = build(source)
    repair_ids = {item["id"] for item in suite["scenarios"]}
    assert len(repair_ids) == 36
    assert all(item["task_id"].startswith("graph-repair-")
               for item in suite["scenarios"])
    assert len(repair_ids) == len(suite["scenarios"])


def test_cross_model_contrast_uses_within_model_savings():
    cells = {}
    for scenario in ("chain-repair", "diamond-repair"):
        cells[(scenario, 7)] = {
            MODELS[0]: {
                "full_restart": {"fault_success": "True", "actual_tokens_fault": "100",
                                 "latency_ms_fault": "100"},
                "selective_recovery": {"fault_success": "True", "actual_tokens_fault": "90",
                                       "latency_ms_fault": "90"},
            },
            MODELS[1]: {
                "full_restart": {"fault_success": "True", "actual_tokens_fault": "200",
                                 "latency_ms_fault": "200"},
                "selective_recovery": {"fault_success": "True", "actual_tokens_fault": "160",
                                       "latency_ms_fault": "160"},
            },
        }
    result = _cross_model_effect(cells)
    assert result["effect"]["token_saving_difference_pp"] == 10.0
    assert result["effect"]["latency_saving_difference_pp"] == 10.0
    assert result["cells"] == 2
