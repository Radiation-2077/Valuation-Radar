import { describe, expect, it } from "vitest";

import type { ReportDetailBlock } from "@/api/types";

import {
  cleanReportNarrative,
  parseConicGradient,
  tableColumnRoles,
  tableHeaders,
  tableRows,
  visibleReportSections,
} from "./report-detail";

describe("report detail helpers", () => {
  it("converts conic gradient ranges into donut segments", () => {
    const segments = parseConicGradient(
      "background:conic-gradient(#1d4ed8 0 21%,#3b82f6 21% 92%,#f59e0b 92% 99%,#dc2626 99% 100%)",
    );

    expect(segments).toEqual([
      { color: "#1d4ed8", value: 21 },
      { color: "#3b82f6", value: 71 },
      { color: "#f59e0b", value: 7 },
      { color: "#dc2626", value: 1 },
    ]);
  });

  it("returns no segments without a conic gradient", () => {
    expect(parseConicGradient("background:#57d6b1")).toEqual([]);
  });

  it("removes market scope prefixes from report narrative", () => {
    expect(cleanReportNarrative("只放 H 股数据，与上一章共用同一套假设。")).toBe(
      "与上一章共用同一套假设。",
    );
    expect(
      cleanReportNarrative("lv-h 高 / lv-m 中 / lv-l 低。共同风险在前，市场间风险在后。"),
    ).toBe("风险等级：高 / 中 / 低。共同风险在前，市场间风险在后。");
    expect(
      cleanReportNarrative(
        "最大回撤情景：A 股约 −31.3%（¥160）／ H 股约 −33.7%（HK$250）",
      ),
    ).toBe("最大回撤情景：A 股约 −31.3%（¥160）；H 股约 −33.7%（HK$250）");
  });

  it("removes internal evidence references from user-facing prose", () => {
    expect(
      cleanReportNarrative(
        "银行业（成熟期；盈利受净息差和信用成本驱动，证据：fact:1064、fact:1224、attempt:2）处于成熟期。",
      ),
    ).toBe("银行业（成熟期；盈利受净息差和信用成本驱动）处于成熟期。");
    expect(
      cleanReportNarrative(
        "利润仍处高位，但不能直接外推。evidence_refs: fact:657, fact:761, fact:762",
      ),
    ).toBe("利润仍处高位，但不能直接外推。");
  });

  it("hides market-specific sections from the other market", () => {
    const sections = [
      {
        id: "quality",
        title: "一、标的质地",
        market: "common",
        blocks: [{ type: "paragraph", text: "共用结论" }],
      },
      {
        id: "position-A",
        title: "六、A 股仓位",
        market: "A",
        blocks: [{ type: "paragraph", text: "仅 A 股" }],
      },
      {
        id: "position-H",
        title: "六、H 股仓位",
        market: "H",
        blocks: [{ type: "paragraph", text: "仅 H 股" }],
      },
    ];

    expect(visibleReportSections(sections, "A").map((section) => section.id)).toEqual([
      "quality",
      "position-A",
    ]);
    expect(visibleReportSections(sections, "H").map((section) => section.id)).toEqual([
      "quality",
      "position-H",
    ]);
  });

  it("renders v1.2 object rows through semantic table columns", () => {
    const block: ReportDetailBlock = {
      type: "table",
      variant: "comparison",
      columns: [
        { key: "metric", label: "维度", role: "label" },
        { key: "value", label: "结果", role: "value" },
        { key: "note", label: "说明", role: "note" },
      ],
      rows: [
        {
          metric: "ROE",
          value: 13.4,
          note: "长期均值为正",
        },
      ],
    };

    expect(tableHeaders(block)).toEqual(["维度", "结果", "说明"]);
    expect(tableRows(block)).toEqual([["ROE", "13.4", "长期均值为正"]]);
    expect(tableColumnRoles(block)).toEqual(["label", "value", "note"]);
  });

  it("limits displayed percentages to one decimal place", () => {
    const block: ReportDetailBlock = {
      type: "table",
      headers: ["说明"],
      rows: [["贴现率差 12.399999999999999%，股息税差 34.44%"]],
    };

    expect(tableRows(block)).toEqual([["贴现率差 12.4%，股息税差 34.4%"]]);
  });

});
