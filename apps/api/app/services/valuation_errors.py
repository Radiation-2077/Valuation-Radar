from __future__ import annotations

from typing import Any


class ValuationBlocked(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        error_code: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.details = dict(details or {})


_MESSAGE_TRANSLATIONS = (
    (
        "patch targets a different base judgment",
        "估值判断引用的上一版基准不一致",
    ),
    (
        "patch targets a different packet",
        "估值判断引用的数据包版本不一致",
    ),
    (
        "judgment base hash does not match published base",
        "上一版估值判断与当前基准不一致",
    ),
    ("missing CNY risk-free rate", "缺少人民币无风险利率"),
    ("missing USD risk-free rate", "缺少美元无风险利率"),
    (
        "assembled card failed schema 1.2 validation",
        "估值数据卡字段不符合当前版本契约",
    ),
    (
        "valuation pipeline stopped with status failed",
        "估值流程执行失败",
    ),
)

_ERROR_CODE_MESSAGES = {
    "judgment_execution_error": "AI 估值判断未通过校验",
    "card_blocked": "估值数据卡缺少必要输入",
    "packet_blocked": "估值所需证据不完整",
    "incomplete_batch": "必需行情数据不完整",
    "unsupported_path": "该资产类型暂不支持自动估值",
    "pipeline_failed": "估值流程执行失败，请查看运行事件或重新开始任务",
    "internal_error": "任务执行出现内部错误",
}


def humanize_valuation_error(
    message: str,
    error_code: str | None = None,
) -> str:
    translated = message
    for source, target in _MESSAGE_TRANSLATIONS:
        translated = translated.replace(source, target)
    if translated != message:
        return translated
    if not message.strip():
        return ""
    if any("\u4e00" <= char <= "\u9fff" for char in message):
        return message
    if message.strip():
        return _ERROR_CODE_MESSAGES.get(error_code or "", message)
    return ""
