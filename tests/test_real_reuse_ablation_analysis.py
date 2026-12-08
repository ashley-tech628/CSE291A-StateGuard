"""Check that failed tasks cannot make the reuse ablation look cheap."""

import pytest

from scripts.analyze_real_reuse_ablation import contrast


def test_cost_contrast_excludes_nonmutual_success():
    def row(success, tokens, milliseconds):
        return {"fault_success": str(success),
                "actual_tokens_fault": str(tokens),
                "latency_ms_fault": str(milliseconds)}

    groups = [
        {"provenance_reuse": row(True, 80, 800),
         "no_result_reuse": row(True, 100, 1000)},
        {"provenance_reuse": row(False, 10, 100),
         "no_result_reuse": row(True, 100, 1000)},
    ]
    result = contrast(groups)
    assert result["completion_difference_pp"] == -50
    assert result["mutually_completed_cells"] == 1
    assert result["token_saving_pct"] == pytest.approx(20)
    assert result["latency_saving_pct"] == pytest.approx(20)
