from __future__ import annotations

from app.services.valuation_errors import humanize_valuation_error


def test_humanizes_known_judgment_and_macro_errors() -> None:
    assert humanize_valuation_error(
        "patch targets a different base judgment"
    ) == "估值判断引用的上一版基准不一致"
    assert humanize_valuation_error(
        "missing CNY risk-free rate",
        "card_blocked",
    ) == "缺少人民币无风险利率"


def test_preserves_empty_error_and_keeps_suffix() -> None:
    assert humanize_valuation_error("") == ""
    assert humanize_valuation_error(
        "missing CNY risk-free rate；已自动创建重试任务 #3"
    ) == "缺少人民币无风险利率；已自动创建重试任务 #3"
    assert humanize_valuation_error(
        "valuation pipeline stopped with status failed",
        "pipeline_failed",
    ) == "估值流程执行失败"
