import type {
  ValuationDetail,
  ValuationRunDetail,
} from "@/api/types";
import {
  formatMoney,
  formatPercent,
} from "@/lib/format";
import { cleanReportNarrative } from "@/lib/report-detail";

export function buildDemoAnswer(
  question: string,
  valuation: ValuationDetail | null,
  run: ValuationRunDetail | null,
): string {
  if (!valuation) {
    return [
      "当前静态演示没有找到这只标的的冻结估值示例。",
      "",
      "你可以返回排名页，选择其他带有完整示例报告的标的。",
      "",
      "> 静态演示回答，基于页面内置示例数据，不调用真实模型。",
    ].join("\n");
  }

  const normalized = question.trim().toLowerCase();
  const fairRange = `${formatMoney(valuation.fair_low, valuation.currency)} – ${formatMoney(valuation.fair_high, valuation.currency)}`;
  const fairMid = formatMoney(valuation.fair_mid, valuation.currency);
  const price = formatMoney(valuation.price, valuation.currency);
  const margin = formatPercent(valuation.safety_margin_pct);
  const verdict = valuation.conclusion.verdict || valuation.verdict;
  const thesis = cleanReportNarrative(valuation.conclusion.thesis);

  if (/(风险|风险点| downside|risk)/i.test(normalized)) {
    const risks = valuation.risks
      .slice(0, 4)
      .map((risk, index) => `${index + 1}. ${cleanReportNarrative(risk)}`)
      .join("\n");
    return [
      `**${valuation.name}的主要风险**`,
      "",
      risks || "示例数据未列出结构化风险。",
      "",
      `下行情景：${cleanReportNarrative(valuation.downside.scenario ?? "需求或估值中枢下移。")}`,
      "",
      "> 静态演示回答，基于冻结示例数据，不调用真实模型。",
    ].join("\n");
  }

  if (/(a股|h股|溢价|跨市场|a\/h|\bah\b)/i.test(normalized)) {
    const peers = valuation.same_company
      .map(
        (item) =>
          `- **${item.market} 股 ${item.code}**：${formatMoney(item.price, item.currency)}，合理区间 ${formatMoney(item.fair_low, item.currency)}–${formatMoney(item.fair_high, item.currency)}，安全边际 ${formatPercent(item.safety_margin_pct)}`,
      )
      .join("\n");
    return [
      `**${valuation.name}的跨市场观察**`,
      "",
      peers || `当前示例只包含 ${valuation.market} 股数据。`,
      "",
      "A 股和 H 股使用各自的价格、汇率、股息税和必要回报率计算，不会直接复制另一边的人民币价格。",
      "",
      "> 静态演示回答，基于冻结示例数据，不调用真实模型。",
    ].join("\n");
  }

  if (/(公式|模型|怎么算|计算|合理|区间|估值|贵|便宜|目标价)/i.test(normalized)) {
    const formulas = run?.formula_cards
      .slice(0, 4)
      .map((item) => `- \`${item.model_id}\`：${cleanReportNarrative(item.description)}`)
      .join("\n");
    return [
      `**${valuation.name}的估值结论**`,
      "",
      `- 当前价：${price}`,
      `- 合理区间：${fairRange}`,
      `- 合理中枢：${fairMid}`,
      `- 当前安全边际：${margin}`,
      `- 当前判断：${verdict}`,
      "",
      thesis,
      "",
      formulas ? `本次示例涉及的模型：\n${formulas}` : "",
      "",
      "> 静态演示回答，基于冻结示例数据，不调用真实模型。",
    ]
      .filter((line) => line !== "")
      .join("\n");
  }

  if (/(假设|增长|回报|参数|敏感)/i.test(normalized)) {
    const assumptions = (run?.assumptions ?? [])
      .slice(0, 6)
      .map(
        (item) =>
          `- **${String(item.key)}** = ${String(item.value)} ${String(item.unit ?? "")}：${cleanReportNarrative(String(item.reason ?? "示例假设"))}`,
      )
      .join("\n");
    return [
      `**${valuation.name}的关键假设**`,
      "",
      assumptions || "示例数据没有提供独立假设明细。",
      "",
      "你可以在估值详情页的“估值假设模拟”中调整参数，页面会立即展示简化模型下的影响。",
      "",
      "> 静态演示回答，基于冻结示例数据，不调用真实模型。",
    ].join("\n");
  }

  if (/(数据|来源|证据|可信|为什么)/i.test(normalized)) {
    return [
      `**${valuation.name}的证据链说明**`,
      "",
      `这份示例报告日期为 ${valuation.analysis_date}，包含 ${run?.facts.length ?? 0} 条冻结事实和 ${run?.formula_cards.length ?? 0} 个模型计算卡。`,
      "",
      "正式产品会保留原始响应快照、报告期、来源尝试和计算 trace；静态演示只展示已冻结的精简结果，不访问实时数据源。",
      "",
      "> 静态演示回答，基于冻结示例数据，不调用真实模型。",
    ].join("\n");
  }

  return [
    `**${valuation.name}当前怎么看**`,
    "",
    `当前示例价格 ${price}，合理区间 ${fairRange}，合理中枢 ${fairMid}，安全边际 ${margin}，页面结论为“${verdict}”。`,
    "",
    thesis,
    "",
    "你可以继续问“主要风险是什么”“合理区间怎么得出”或“A 股和 H 股有什么差异”。",
    "",
    "> 静态演示回答，基于冻结示例数据，不调用真实模型。",
  ].join("\n");
}
