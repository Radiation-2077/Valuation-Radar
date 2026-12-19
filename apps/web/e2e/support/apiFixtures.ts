import type { Page } from "@playwright/test";

import financialCard from "../../src/fixtures/cards/financial-ah.json" with {
  type: "json",
};

type JsonObject = Record<string, unknown>;

const PROFILE_WEIGHTS = {
  conservative: {
    label: "稳健",
    description: "以安全边际与稳定性为主",
    weights: { margin: 0.5, base: 0.2, risk: 0.2, stability: 0.1 },
  },
  balanced: {
    label: "均衡",
    description: "兼顾安全边际与预期收益",
    weights: { margin: 0.35, base: 0.3, risk: 0.2, stability: 0.15 },
  },
  aggressive: {
    label: "进取",
    description: "以预期收益为主",
    weights: { margin: 0.25, base: 0.4, risk: 0.15, stability: 0.2 },
  },
} as const;

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function item(options: {
  id: number;
  name: string;
  market: string;
  code: string;
  currency: string;
  expected: number;
  path?: string;
  industry?: string;
  isEtf?: boolean;
  excluded?: boolean;
}): JsonObject {
  const total = options.excluded ? 41.2 : 84 - options.id / 100;
  return {
    valuation_market_id: options.id,
    report_id: options.id + 1000,
    instrument_id: options.id + 2000,
    name: options.name,
    market: options.market,
    code: options.code,
    currency: options.currency,
    industry: options.industry ?? "先进制造",
    path: options.path ?? "cyclical",
    analysis_date: "2026-11-26",
    stale_days: 5,
    price: 250,
    price_date: "2026-12-01",
    fair_low: 320,
    fair_mid: 360,
    fair_high: 400,
    safety_margin_pct: 30.5,
    expected_return: {
      dividend: 2,
      growth: 12,
      valuation: 20,
      fx: 0,
      total: options.expected,
    },
    max_drawdown_pct: -18,
    verdict: "分批买入",
    thesis:
      "示例企业具备可验证的盈利基础，当前价格相对中性价值留有安全边际；这里使用固定 E2E 数据验证布局和交互。",
    confidence: "中",
    rank: options.excluded ? null : 1,
    score: {
      margin: 80,
      base: 86,
      risk: 70,
      stability: 78,
      total,
      band: "A",
    },
    base_income: 4,
    risk_adjusted_ratio: 2.4,
    value_reliance: 0.4,
    risk_flags: [],
    excluded_reasons: options.excluded ? ["估值数据已过期"] : [],
    is_etf: Boolean(options.isEtf),
  };
}

export function rankingFixture(profileName: string, market?: string | null): JsonObject {
  const profile = PROFILE_WEIGHTS[
    profileName as keyof typeof PROFILE_WEIGHTS
  ] ?? PROFILE_WEIGHTS.balanced;
  const catal = item({
    id: 101,
    name: "宁德时代",
    market: "A",
    code: "300750.SZ",
    currency: "CNY",
    expected: 40,
    industry: "动力电池",
  });
  const aItems = [
    catal,
    item({
      id: 102,
      name: "招商银行",
      market: "A",
      code: "600036.SH",
      currency: "CNY",
      expected: 12,
      path: "financial",
      industry: "银行",
    }),
    item({
      id: 103,
      name: "紫金矿业",
      market: "A",
      code: "601899.SH",
      currency: "CNY",
      expected: 16,
      industry: "有色金属",
    }),
    item({
      id: 107,
      name: "中国平安",
      market: "A",
      code: "601318.SH",
      currency: "CNY",
      expected: 14,
      path: "financial",
      industry: "保险",
    }),
  ];
  const hItems = [
    item({
      id: 104,
      name: "中国平安",
      market: "H",
      code: "02318.HK",
      currency: "HKD",
      expected: 15,
      path: "financial",
      industry: "保险",
    }),
    item({
      id: 105,
      name: "招商银行",
      market: "H",
      code: "03968.HK",
      currency: "HKD",
      expected: 14,
      path: "financial",
      industry: "银行",
    }),
    item({
      id: 106,
      name: "中国海油",
      market: "H",
      code: "00883.HK",
      currency: "HKD",
      expected: 13,
      industry: "能源",
    }),
  ];
  const etf = item({
    id: 201,
    name: "示例宽基ETF",
    market: "CN",
    code: "510300",
    currency: "CNY",
    expected: 10,
    path: "etf",
    industry: "宽基 ETF",
    isEtf: true,
  });
  const excluded = item({
    id: 301,
    name: "待更新标的",
    market: "A",
    code: "600001.SH",
    currency: "CNY",
    expected: 8,
    industry: "示例行业",
    excluded: true,
  });
  const filtered = market === "A"
    ? [aItems[1], aItems[2], aItems[3]]
    : market === "H"
    ? hItems
    : [...aItems, ...hItems];
  const mainBoard = filtered.filter(
    (entry) =>
      !entry.is_etf
      && Array.isArray(entry.excluded_reasons)
      && entry.excluded_reasons.length === 0,
  );
  const topThree = mainBoard.slice(0, 3);
  return {
    profile: profileName,
    profile_label: profile.label,
    profile_description: profile.description,
    profile_weights: profile.weights,
    algorithm_version: "e2e-fixture",
    main_board: mainBoard,
    etfs: market && market !== "CN" ? [] : [etf],
    excluded:
      market && market !== "A"
        ? []
        : [excluded],
    top_three: topThree,
    counts: {
      main_board: mainBoard.length,
      etfs: market && market !== "CN" ? 0 : 1,
      excluded: 1,
    },
    freshness: {
      ranking_as_of: "2026-12-01T10:00:00",
      latest_analysis_date: "2026-11-26",
      latest_price_date: "2026-12-01",
      stale_after_days: 7,
      stale_units: 1,
      status: "current",
    },
    available_industries: ["动力电池", "银行", "有色金属", "保险", "能源"],
    available_paths: ["cyclical", "financial", "etf"],
    available_markets: ["A", "H", "CN"],
  };
}

export function valuationFixture(id: number): JsonObject {
  const card = clone(financialCard) as JsonObject & {
    markets: JsonObject[];
    quality: JsonObject;
    conclusion: JsonObject;
    presentation: { sections: JsonObject[] };
  };
  const market = card.markets.find((entry) => entry.market === "A") ?? card.markets[0];
  const sections = card.presentation.sections
    .filter((section) => !section.market || section.market === "A" || section.market === "common")
    .map((section) => {
      let title = String(section.title);
      if (section.id === "dashboard-a") title = "决策仪表盘";
      if (section.id === "quality") title = "一、标的质地";
      if (section.id === "cycle") title = "二、产业周期定位";
      if (section.id === "cross-market") title = "三、跨市场校正";
      if (section.id === "valuation-a") title = "A 股估值";
      if (section.id === "position-a") title = "六、操作建议与仓位管理";
      if (section.id === "expected-return-a") title = "七、预期收益率";
      if (section.id === "risks-a") title = "八、风险提示";
      if (section.id === "conclusion-a") title = "九、关键结论";
      return { ...section, title };
    });
  for (const section of sections) {
    const blocks = section.blocks as JsonObject[];
    for (const block of blocks) {
      if (block.type === "range_position" && block.market === "A") {
        block.min = 280;
        block.fair_low = 320;
        block.fair_mid = 360;
        block.fair_high = 400;
        block.max = 420;
        block.current_price = 250;
        block.scenario_explanation = "正常化 EPS 与目标倍数共同决定合理区间。";
        block.scenarios = [
          { key: "conservative", label: "保守", price: 320 },
          { key: "base", label: "中性", price: 360 },
          { key: "optimistic", label: "乐观", price: 400 },
        ];
      }
      if (block.type === "valuation_scenarios" && block.market === "A") {
        block.current_price = 250;
        block.items = [
          { key: "conservative", label: "保守", price: 320 },
          { key: "base", label: "中性", price: 360 },
          { key: "optimistic", label: "乐观", price: 400 },
        ];
      }
      if (block.type === "position_tiers" && block.market === "A") {
        block.items = [
          { level: 1, price: 232.74, trigger_type: "valuation", condition: "首笔", allocation_pct: 40, active: true },
          { level: 2, price: 210, trigger_type: "evidence", condition: "证据确认", allocation_pct: 35, active: false },
          { level: 3, price: 190, trigger_type: "stabilization", condition: "止跌确认", allocation_pct: 25, active: false },
        ];
      }
      if (block.type === "return_stack" && block.market === "A") {
        block.items = [
          { source: "dividend", label: "股息", value_pct: 3 },
          { source: "growth", label: "增长", value_pct: 12 },
          { source: "valuation", label: "估值修复", value_pct: 20 },
        ];
        block.total_pct = 35;
      }
      if (block.type === "premium_donut") {
        block.items = [
          { label: "股息税差", contribution_pct: 10, share_pct: 40, tone: "green" },
          { label: "贴现率差", contribution_pct: 7, share_pct: 28, tone: "blue" },
          { label: "市场分割与筹码", contribution_pct: 6, share_pct: 24, tone: "gold" },
          { label: "残余（真实相对贵贱）", contribution_pct: 2, share_pct: 8, tone: "red" },
        ];
      }
    }
    if (section.id === "cycle") {
      blocks.splice(1, 0, {
        type: "heading",
        level: 3,
        text: "周期位置信号",
      }, {
        type: "table",
        headers: ["信号", "当前判断"],
        rows: [
          ["行业阶段", "成熟期"],
          ["景气方向", "平稳"],
        ],
      });
    }
    if (section.id === "cross-market") {
      const donutIndex = blocks.findIndex((block) => block.type === "premium_donut");
      blocks.splice(donutIndex, 0, {
        type: "heading",
        level: 3,
        text: "A/H 溢价分解：",
      });
    }
    if (section.id === "valuation-a") {
      const scenarioIndex = blocks.findIndex(
        (block) => block.type === "valuation_scenarios",
      );
      blocks.splice(scenarioIndex + 1, 0, {
        type: "paragraph",
        text: "正常化 EPS 与目标倍数共同决定合理区间。",
      });
    }
    if (section.id === "position-a") {
      blocks.unshift({
        type: "table",
        headers: ["档位", "触发价", "占计划买入"],
        rows: [
          ["估值触发", "¥232.74", "40%"],
          ["证据确认", "¥210.00", "35%"],
          ["止跌确认", "¥190.00", "25%"],
        ],
      });
    }
    if (section.id === "risks-a") {
      blocks.unshift({
        type: "paragraph",
        text: "风险等级：高 / 中 / 低。共同风险在前，市场间风险在后；H 股约含额外流动性与税负风险。",
      });
    }
  }
  if (id === 1) {
    const valuation = sections.find((section) => section.id === "valuation-a");
    const blocks = valuation?.blocks as JsonObject[];
    const scenarios = blocks.find((block) => block.type === "valuation_scenarios");
    scenarios!.items = [
      { key: "conservative", label: "保守", price: 4.5 },
      { key: "base", label: "中性", price: 5.3, highlight: true },
      { key: "optimistic", label: "乐观", price: 6.3 },
    ];
  }
  const valuation = market.valuation as JsonObject;
  valuation.percentile = id === 34 ? null : 25;
  valuation.dividend_yield_after_tax = id === 34 ? null : 3.2;
  const gauges = [
    { key: "safety_margin", label: "安全边际", value: id === 34 ? 8.2 : 30.5 },
    { key: "percentile", label: "估值历史分位", value: id === 34 ? null : 25 },
    { key: "dividend", label: "税后股息率", value: id === 34 ? null : 3.2 },
    { key: "certainty", label: "估值确定性", value: 75 },
  ];
  const dashboard = sections.find((section) => section.id === "dashboard-a");
  if (dashboard) {
    dashboard.blocks = [{
      type: "gauges",
      items: gauges.map((gauge) => ({
        key: gauge.key,
        label: gauge.label,
        value: gauge.value,
        display_value: gauge.value === null ? "未获取" : `${gauge.value}%`,
        kind: gauge.key === "dividend" ? "score_0_100" : gauge.key,
        tone: "info",
      })),
    }];
  }
  return {
    valuation_market_id: id,
    latest_valuation_market_id: id,
    report_id: id + 1000,
    valuation_run_id: "run:e2e-fixture",
    run_status: "completed",
    run_replayable: true,
    previous_published_run_id: null,
    instrument_id: 2008,
    name: "宁德时代",
    market: "A",
    code: "300750.SZ",
    currency: "CNY",
    asset_type: "stock",
    path: "cyclical",
    industry: "动力电池",
    analysis_date: "2026-11-26",
    generated_at: "2026-11-26T10:00:00",
    price_date: "2026-12-01",
    stale_days: 5,
    quality: {
      rating: 4,
      label: "质地良好",
      score: 8,
      moat: "strong",
      gate_pass: true,
      gate_reason: "",
    },
    cycle: { stage: "成熟期", position: 55 },
    conclusion: {
      verdict: "分批买入",
      summary: "估值处于合理区间，等待价格与基本面证据形成共振。",
      thesis: String(card.conclusion.thesis),
      confidence: "中",
    },
    price: 250,
    baseline_price: 250,
    current_price: 250,
    fair_low: 320,
    fair_mid: 360,
    fair_high: 400,
    safety_margin_pct: 30.5,
    effective_safety_margin_pct: 30.5,
    valuation,
    gauges: Object.fromEntries(
      gauges.filter((gauge) => gauge.value !== null).map((gauge) => [gauge.key, gauge.value]),
    ),
    expected_return: { dividend: 3, growth: 12, valuation: 20, fx: 0, total: 35 },
    downside: { max_drawdown_pct: -18, scenario: "需求增速下行。" },
    position: {
      tranches: [
        { level: 1, price: 232.74, allocation_pct: 40, active: true },
        { level: 2, price: 210, allocation_pct: 35, active: false },
        { level: 3, price: 190, allocation_pct: 25, active: false },
      ],
    },
    verdict: "分批买入",
    score: { margin: 80, base: 86, risk: 70, stability: 78, total: 84, band: "A" },
    risks: ["需求增速下行", "原材料价格波动"],
    missing: [],
    notes: "E2E 固定数据。",
    risk_flags: [],
    excluded_reasons: [],
    same_company: card.markets.map((entry) => ({
      ...entry,
      expected_total: (entry.expected_return as JsonObject).total,
      max_drawdown_pct: (entry.downside as JsonObject).max_drawdown_pct,
      gauges: {},
    })),
    macro: { rf_cny: 1.6, hk_cny: 0.85 },
    report_detail: { sections },
  };
}

export function installDefaultApiRoutes(page: Page): void {
  void page.route("**/api/v1/**", (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/api/v1/rankings") {
      return route.fulfill({
        json: rankingFixture(
          url.searchParams.get("profile") ?? "balanced",
          url.searchParams.get("market"),
        ),
      });
    }
    const valuationMatch = url.pathname.match(/^\/api\/v1\/valuations\/(\d+)$/);
    if (valuationMatch) {
      return route.fulfill({ json: valuationFixture(Number(valuationMatch[1])) });
    }
    const simulationMatch = url.pathname.match(
      /^\/api\/v1\/valuations\/(\d+)\/simulate$/,
    );
    if (simulationMatch) {
      const valuation = valuationFixture(Number(simulationMatch[1]));
      return route.fulfill({
        json: {
          schema_version: "1.0",
          basis_run_id: "run:e2e-fixture",
          instrument_id: valuation.instrument_id,
          instrument_name: valuation.name,
          market: valuation.market,
          currency: valuation.currency,
          assumptions: [
            {
              key: "long_term_growth",
              label: "长期增长",
              value: 5,
              unit: "%/年",
              minimum: -5,
              maximum: 20,
              step: 0.5,
              group: "model",
              model_id: "pb_roe",
              model_label: "PB-ROE",
              reason: "E2E 固定假设",
            },
            {
              key: "required_return_a",
              label: "A 股必要回报率",
              value: 9,
              unit: "%/年",
              minimum: 0,
              maximum: 30,
              step: 0.5,
              group: "model",
              model_id: "pb_roe",
              model_label: "PB-ROE",
              reason: "E2E 固定假设",
            },
          ],
          model_ids: ["pb_roe"],
          model_labels: ["PB-ROE"],
          baseline: {
            price: valuation.price,
            fair_low: valuation.fair_low,
            fair_mid: valuation.fair_mid,
            fair_high: valuation.fair_high,
            safety_margin_pct: valuation.safety_margin_pct,
            expected_return: valuation.expected_return,
            downside: valuation.downside,
            verdict: { code: "accumulate", label: "分批买入" },
          },
          simulated: {
            price: valuation.price,
            fair_low: 330,
            fair_mid: 370,
            fair_high: 410,
            safety_margin_pct: 32.4,
            expected_return: valuation.expected_return,
            downside: valuation.downside,
            verdict: { code: "accumulate", label: "分批买入" },
          },
          conclusion: valuation.conclusion,
          card: { name: valuation.name },
          published: false,
          override_sha256: "e2e",
        },
      });
    }
    if (url.pathname === "/api/v1/schedule") {
      return route.fulfill({
        json: {
          enabled: true,
          frequency: "trading_daily",
          run_time: "18:00",
          timezone: "Asia/Shanghai",
          calendar_mode: "CN",
          scope: "all",
          revaluation_mode: "weekly_event",
          stale_after_days: 7,
          next_run_at: "2026-12-02T18:00:00",
          updated_at: "2026-12-01T10:00:00",
        },
      });
    }
    if (url.pathname === "/api/v1/ai-settings/deepseek") {
      return route.fulfill({
        json: {
          provider: "deepseek",
          base_url: "https://api.deepseek.com",
          model: "deepseek-flash",
          judgment_model: "deepseek-flash",
          configured: true,
          token_hint: "••••9abc",
          managed_by: "panel",
          updated_at: "2026-12-01T10:00:00Z",
        },
      });
    }
    if (url.pathname === "/api/v1/jobs") {
      return route.fulfill({ json: { items: [defaultJob()] } });
    }
    if (url.pathname === "/api/v1/jobs/1000/debug") {
      return route.fulfill({
        json: {
          job: defaultJob(),
          events: [{ at: "2026-12-01T10:00:00", phase: "valuing", message: "正在估值" }],
          ai_runs: [],
          current_action: "读取冻结证据",
          ai_events: [
            {
              sequence: 1,
              kind: "info",
              message: "DeepSeek API 请求已发送 · POST /chat/completions · deepseek-flash",
            },
          ],
        },
      });
    }
    if (url.pathname === "/api/v1/instruments") {
      return route.fulfill({ json: { items: [] } });
    }
    if (/^\/api\/v1\/instruments\/\d+\/ask-codex\/conversations$/.test(url.pathname)) {
      return route.fulfill({ json: [] });
    }
    return route.fulfill({
      status: 404,
      json: { detail: { message: `No E2E fixture for ${url.pathname}` } },
    });
  });
}

function defaultJob(): JsonObject {
  return {
    id: 1000,
    job_type: "valuation_refresh",
    trigger: "manual",
    scope: "instrument:8",
    status: "succeeded",
    phase: "published",
    scheduled_for: null,
    started_at: "2026-12-01T10:00:00",
    finished_at: "2026-12-01T10:10:00",
    error: "",
    error_code: null,
    error_json: null,
    valuation_run_id: "run:e2e-fixture",
    details: {
      instrument: "宁德时代",
      execution_seconds: 600,
      resume_count: 0,
      valuation_kind: "revaluation",
      prior_report_count: 1,
    },
    created_at: "2026-12-01T10:00:00",
  };
}
