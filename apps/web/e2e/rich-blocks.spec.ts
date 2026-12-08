import { expect, test } from "./support/test";
import { valuationFixture } from "./support/apiFixtures";

test("renders structured formulas, rich text, bullets and tables", async ({ page }) => {
  const valuationMarketId = 101;

  await page.route(`**/api/v1/valuations/${valuationMarketId}*`, async (route) => {
    const payload = valuationFixture(valuationMarketId);
    payload.report_detail.sections = [
      {
        id: "cross_market_formula",
        title: "A/H 溢价公式预览",
        market: "common",
        blocks: [
          {
            type: "formula",
            latex:
              "\\frac{D}{P_A}(1-t_A)+g=\\frac{D}{P_H}(1-t_H)+g \\Longrightarrow \\frac{P_A}{P_H}=\\frac{1-t_A}{1-t_H}",
            caption: "同一现金流下，A/H 税后股息率应相等",
          },
          {
            type: "table",
            headers: ["投资者类型", "合理比价", "A 合理溢价"],
            rows: [
              ["个人长期（A 0% vs H 20%）", "1.25", "+25%"],
              ["个人（A 0% vs H 10%）", "1.11", "+11%"],
              ["企业免税（0% vs 0%）", "1.00", "0%"],
            ],
          },
          {
            type: "bullets",
            items: [
              "**股息率越高**，税费差对合理溢价的影响越大",
              "低股息、高成长标的受影响较小",
            ],
          },
          {
            type: "callout",
            tone: "info",
            title: "政策提示",
            body: "红利税政策以税务机关最新口径为准，变动会直接改变合理溢价。",
            summary: true,
          },
        ],
      },
    ];
    await route.fulfill({ json: payload });
  });

  await page.goto(`/valuations/${valuationMarketId}?profile=balanced`);
  await expect(page.getByRole("heading", { name: "A/H 溢价公式预览" })).toBeVisible();
  await expect(page.locator(".math-formula--display .katex").first()).toBeVisible();
  await expect(
    page.getByRole("cell", { name: /个人长期（A 0\.0% vs H 20\.0%）/ }),
  ).toBeVisible();
  await expect(page.getByText("低股息、高成长标的受影响较小")).toBeVisible();
  await expect(page.getByText("政策提示")).toBeVisible();
});

test("renders the v2 explained valuation and fixed Ask Codex entry", async ({
  page,
}) => {
  const valuationMarketId = 102;
  await page.route(
    `**/api/v1/valuations/${valuationMarketId}*`,
    async (route) => {
      const payload = valuationFixture(valuationMarketId);
      payload.report_detail.sections = [
        {
          id: "quality",
          role: "quality",
          title: "标的质地",
          market: "common",
          blocks: [
            {
              type: "quality_radar",
              profile: "银行",
              status: "unrated",
              score: null,
              dimensions: [
                "资产质量",
                "资本与拨备",
                "盈利能力",
                "负债与流动性",
                "客户基础与特许经营",
              ].map((label, index) => ({
                key: `dimension-${index}`,
                label,
                score: null,
                status: "unrated",
                assessment: "核心数据待补。",
                metrics: [
                  {
                    label: "净利率",
                    value: 8.42,
                    display: "净利率 8.42%",
                    score: 7.1,
                  },
                ],
              })),
            },
          ],
        },
        {
          id: "valuation-a",
          role: "valuation",
          title: "估值逻辑",
          market: "A",
          blocks: [
            {
              type: "valuation_walkthrough",
              primary_model: {
                guide_id: "pb_roe",
                display_name: "PB-ROE",
                intro: "示例银行适合使用 PB-ROE。",
                guide: "用净资产和资本回报估算合理 PB。",
                inputs: [
                  {
                    key: "roe",
                    label: "可持续 ROE",
                    display_value: "11.47%",
                    kind: "fact",
                    evidence: {},
                  },
                ],
                formula: {
                  latex: "PB_{fair}=\\frac{ROE-g}{r-g}",
                  legend: {},
                },
                steps: [
                  {
                    label: "合理 PB",
                    expression: "(ROE - g) / (r - g)",
                    result: "1.00x",
                  },
                ],
              },
              range: {
                currency: "CNY",
                current_price: 42.05,
                fair_low: 39.7,
                fair_mid: 46.71,
                fair_high: 53.72,
                zone: "处于合理区间",
                conclusion: "",
              },
            },
          ],
        },
        {
          id: "position-a",
          role: "position",
          title: "仓位管理",
          market: "A",
          blocks: [
            {
              type: "position_plan",
              currency: "CNY",
              current_price: 42.05,
              weighted_average_price: 36.17,
              current_action: "尚未触发第一档。",
              items: [
                {
                  level: 1,
                  price: 39.7,
                  distance_pct: -5.6,
                  trigger_type: "valuation",
                  condition: "进入合理区间下沿",
                  allocation_pct: 100,
                  active: false,
                },
              ],
            },
          ],
        },
        {
          id: "expected-return-a",
          role: "expected_return",
          title: "预期收益",
          market: "A",
          blocks: [
            {
              type: "return_breakdown",
              items: [
                { source: "dividend", label: "股息", value_pct: 3.8 },
                { source: "growth", label: "增长", value_pct: 3 },
              ],
              total_pct: 6.8,
            },
          ],
        },
        {
          id: "conclusion-a",
          role: "conclusion",
          title: "当前评价",
          market: "A",
          blocks: [
            {
              type: "final_assessment",
              verdict: "观察等待",
              reasons: ["现价尚未进入第一档。"],
              next_action: "等待价格和数据同时满足条件。",
            },
          ],
        },
      ];
      await route.fulfill({ json: payload });
    },
  );

  await page.goto(`/valuations/${valuationMarketId}?profile=balanced`);
  await expect(page.getByText("待评级", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("净利率 8.42%", { exact: true }).first()).toBeVisible();
  await expect(
    page.locator(".quality-metric-row").first().locator(".n-tag"),
  ).toHaveCount(0);
  await expect(page.locator(".valuation-walkthrough, .valuation-formula-card")).toHaveCount(1);
  await expect(page.locator(".katex-error")).toHaveCount(0);
  await expect(page.getByText("加权平均买入价")).toBeVisible();
  await expect(page.getByText("下一观察点")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "展开问 AI" }),
  ).toBeVisible();
});

test("renders cyclical position and cross-market premium decomposition", async ({
  page,
}) => {
  await page.emulateMedia({ colorScheme: "light" });
  const valuationMarketId = 104;
  await page.route(
    `**/api/v1/valuations/${valuationMarketId}*`,
    async (route) => {
      const payload = valuationFixture(valuationMarketId);
      payload.report_detail.sections = [
        {
          id: "cycle",
          role: "cycle",
          title: "产业周期与市场结构",
          market: "common",
          blocks: [
            { type: "industry_lifecycle", stage: "成熟期" },
            {
              type: "metric_cards",
              items: [
                {
                  label: "景气周期位置",
                  value: "62/100",
                  detail: "0 为谷底、50 为中性、100 为顶峰。",
                },
              ],
            },
            {
              type: "industry_cycle",
              position: 62,
              phase: "pullback",
              direction: "down",
            },
          ],
        },
        {
          id: "cross-market",
          role: "cross_market",
          title: "跨市场与溢价",
          market: "common",
          blocks: [
            {
              type: "metric_cards",
              items: [
                {
                  label: "历史结构性区间",
                  value: "-7.0% ~ +4.3%",
                  detail: "A/H 月线历史结构性溢价区间。",
                },
              ],
            },
            {
              type: "premium_donut",
              market_pair: ["A", "H"],
              total_premium_pct: 15,
              items: [
                {
                  label: "股息税差",
                  contribution_pct: 25,
                  share_pct: 20.94,
                  tone: "blue",
                },
                {
                  label: "贴现率差",
                  contribution_pct: 26.42,
                  share_pct: 22.13,
                  tone: "green",
                },
                {
                  label: "市场分割与筹码",
                  contribution_pct: -52.19,
                  share_pct: 43.72,
                  tone: "gold",
                },
                {
                  label: "残余（真实相对贵贱）",
                  contribution_pct: 15.77,
                  share_pct: 13.21,
                  tone: "red",
                },
              ],
            },
          ],
        },
      ];
      await route.fulfill({ json: payload });
    },
  );

  await page.goto(`/valuations/${valuationMarketId}?profile=balanced`);
  await expect(page.locator(".industry-cycle-chart")).toBeVisible();
  await expect(page.getByText("景气周期位置", { exact: true })).toBeVisible();
  await expect(page.getByText("当前：↓ 高位回落")).toBeVisible();
  await expect(page.locator(".premium-donut-chart")).toBeVisible();
  await expect(page.locator(".premium-donut-chart")).toHaveAttribute(
    "data-border-width",
    "1",
  );
  await expect(page.locator(".premium-donut-chart")).toHaveAttribute(
    "data-border-color",
    "rgba(255, 255, 255, 0.88)",
  );
  await expect(page.getByText("历史结构性区间", { exact: true }).last()).toBeVisible();
  await expect(
    page.getByRole("img", { name: /股息税差.*贴现率差.*市场分割与筹码.*残余/ }),
  ).toBeVisible();
});

test("does not expose internal evidence refs in Ask Codex messages", async ({
  page,
}) => {
  const valuationMarketId = 103;
  await page.route("**/api/v1/instruments/*/ask-codex/conversations", (route) => {
    if (route.request().method() === "GET") {
      return route.fulfill({
        json: [
          {
            id: 9,
            instrument_id: 8,
            title: "估值疑问",
            latest_run_id: "run:e2e-fixture",
            latest_published_run_id: "run:e2e-fixture",
            version_outdated: false,
            status: "active",
            created_at: "2026-12-04T00:00:00",
            updated_at: "2026-12-04T00:00:00",
          },
        ],
      });
    }
    return route.continue();
  });
  await page.route(
    "**/api/v1/instruments/*/ask-codex/conversations/9",
    (route) =>
      route.fulfill({
        json: {
          conversation: {
            id: 9,
            instrument_id: 8,
            title: "估值疑问",
            latest_run_id: "run:e2e-fixture",
            latest_published_run_id: "run:e2e-fixture",
            version_outdated: false,
            status: "active",
            created_at: "2026-12-04T00:00:00",
            updated_at: "2026-12-04T00:00:00",
          },
          messages: [
            {
              id: 1,
              role: "assistant",
              content_blocks: [
                {
                  type: "paragraph",
                  text: "合理中枢来自 PB 与每股净资产的乘积。",
                },
              ],
              valuation_run_id: "run:e2e-fixture",
              selected_ref:
                "model:pb_roe,node:pb_roe.fair_pb,fact:628,assumption:long_term_growth",
              explanation_modes: [],
              grounding_status: "partially_grounded",
              skill_name: "valuation-explain",
              skill_version: "1.0.0",
              context_manifest_path: "",
              context_manifest_sha256: "",
              prompt_sha256: "",
              explanation_sha256: "",
              model_name: "codex",
              model_version: "",
              input_tokens: 1,
              output_tokens: 1,
              status: "completed",
              error_code: null,
              created_at: "2026-12-04T00:00:00",
            },
          ],
        },
      }),
  );

  await page.goto(`/valuations/${valuationMarketId}?profile=balanced`);
  await page.getByRole("button", { name: "展开问 AI" }).click();
  const panel = page.getByRole("dialog", { name: "问 AI" });
  await expect(panel).toContainText("合理中枢来自 PB 与每股净资产的乘积");
  await expect(panel).toContainText("部分有据");
  await expect(panel).toContainText("首字等待 未采样");
  await expect(panel).toContainText("输出速度 未采样");
  await expect(panel).not.toContainText("model:pb_roe");
  await expect(panel).not.toContainText("fact:628");
  await expect(panel).not.toContainText("assumption:long_term_growth");
});

test("keeps a single empty state after repeated Ask Codex failures", async ({
  page,
}) => {
  const conversation = {
    id: 4,
    instrument_id: 8,
    title: "空会话",
    latest_run_id: "run:e2e-fixture",
    latest_published_run_id: "run:e2e-fixture",
    version_outdated: false,
    status: "active",
    created_at: "2026-12-08T00:00:00",
    updated_at: "2026-12-08T00:00:00",
  };
  await page.route("**/api/v1/instruments/*/ask-codex/conversations", (route) =>
    route.fulfill({ json: [conversation] }),
  );
  await page.route(
    "**/api/v1/instruments/*/ask-codex/conversations/4",
    (route) => route.fulfill({ json: { conversation, messages: [] } }),
  );
  await page.route(
    "**/api/v1/instruments/*/ask-codex/conversations/4/messages/stream",
    (route) =>
      route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: 'event: error\ndata: {"message":"上下文超限"}\n\n',
      }),
  );

  await page.goto("/valuations/103?profile=balanced");
  await page.getByRole("button", { name: "展开问 AI" }).click();
  const panel = page.getByRole("dialog", { name: "问 AI" });
  const input = panel.getByPlaceholder("例如：资产负债情况健康吗？也可以问其他标的。");

  for (let attempt = 0; attempt < 3; attempt += 1) {
    await input.fill("福耀玻璃的资产负债不太乐观吗");
    await panel.getByRole("button", { name: "发送" }).click();
    await expect(input).toBeEnabled();
  }

  await expect(panel.locator(".ask-float-messages > .n-empty")).toHaveCount(1);
});

test("manages AI history, starts a new chat and regenerates from a user node", async ({
  page,
}) => {
  const baseConversation = {
    instrument_id: 8,
    latest_run_id: "run:e2e-fixture",
    latest_published_run_id: "run:e2e-fixture",
    version_outdated: false,
    status: "active",
    created_at: "2026-12-08T00:00:00",
    updated_at: "2026-12-08T00:00:00",
  };
  const firstConversation = {
    ...baseConversation,
    id: 4,
    title: "福耀玻璃的资产负债不太乐观吗",
  };
  const secondConversation = {
    ...baseConversation,
    id: 12,
    title: "对比宁德时代",
    updated_at: "2026-12-07T00:00:00",
  };
  const message = (
    id: number,
    role: "user" | "assistant",
    text: string,
  ) => ({
    id,
    role,
    content_blocks: [{ type: "paragraph", text }],
    valuation_run_id: "run:e2e-fixture",
    selected_ref: "",
    explanation_modes: [],
    grounding_status: "",
    skill_name: "valuation-explain",
    skill_version: "1.0.0",
    context_manifest_path: "",
    context_manifest_sha256: "",
    prompt_sha256: "",
    explanation_sha256: "",
    model_name: "deepseek-flash",
    model_version: "deepseek-flash",
    input_tokens: role === "assistant" ? 11163 : 0,
    output_tokens: role === "assistant" ? 418 : 0,
    first_token_ms: role === "assistant" ? 860 : null,
    stream_duration_ms: role === "assistant" ? 2260 : null,
    status: "completed",
    error_code: null,
    created_at: "2026-12-08T00:00:00",
  });
  let retryPayload: Record<string, unknown> | null = null;

  await page.route("**/api/v1/instruments/*/ask-codex/conversations", (route) =>
    route.fulfill({ json: [firstConversation, secondConversation] }),
  );
  await page.route(
    "**/api/v1/instruments/*/ask-codex/conversations/4",
    (route) =>
      route.fulfill({
        json: {
          conversation: firstConversation,
          messages: [
            message(1, "user", "福耀玻璃的资产负债不太乐观吗"),
            message(2, "assistant", "资产负债率约 50%，整体可控。"),
          ],
        },
      }),
  );
  await page.route(
    "**/api/v1/instruments/*/ask-codex/conversations/12",
    (route) =>
      route.fulfill({
        json: {
          conversation: secondConversation,
          messages: [
            message(
              11,
              "assistant",
              "**宁德时代**的对比回答。 https://example.com/source",
            ),
          ],
        },
      }),
  );
  await page.route(
    "**/api/v1/instruments/*/ask-codex/conversations/4/messages/stream",
    (route) => {
      retryPayload = route.request().postDataJSON() as Record<string, unknown>;
      return route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: 'event: error\ndata: {"message":"测试重新生成"}\n\n',
      });
    },
  );
  await page.route(
    "**/api/v1/instruments/*/ask-codex/conversations/4",
    (route) => {
      if (route.request().method() === "DELETE") {
        return route.fulfill({ json: { ...firstConversation, status: "deleted" } });
      }
      return route.fulfill({
        json: {
          conversation: firstConversation,
          messages: [
            message(1, "user", "福耀玻璃的资产负债不太乐观吗"),
            message(2, "assistant", "资产负债率约 50%，整体可控。"),
          ],
        },
      });
    },
  );

  await page.goto("/valuations/103?profile=balanced");
  await page.getByRole("button", { name: "展开问 AI" }).click();
  const panel = page.getByRole("dialog", { name: "问 AI" });

  await panel.getByRole("button", { name: "历史" }).click();
  await expect(panel.locator(".ask-history-sidebar")).toContainText("对比宁德时代");
  await panel
    .locator(".ask-history-item")
    .filter({ hasText: "对比宁德时代" })
    .click();
  await expect(panel).toContainText("宁德时代的对比回答");
  await expect(panel.locator(".ask-markdown strong")).toContainText("宁德时代");
  await expect(panel.locator(".ask-markdown a")).toHaveAttribute(
    "href",
    "https://example.com/source",
  );
  await expect(panel).toContainText("Token 11,163 / 418");
  await expect(panel).toContainText("首字等待 0.86 秒");
  await expect(panel).toContainText("输出 185.0 tok/s");

  await panel.getByRole("button", { name: "新对话" }).click();
  await expect(panel).toContainText("新对话已准备好");

  await panel.getByRole("button", { name: "历史" }).click();
  await panel
    .locator(".ask-history-item")
    .filter({ hasText: "福耀玻璃的资产负债" })
    .click();
  await panel.getByRole("button", { name: "修改重问" }).click();
  await expect(panel).toContainText("发送后会删除这条提问及其后的全部消息");
  await panel.getByRole("button", { name: "深度思考" }).click();
  await panel.getByRole("button", { name: "联网搜索" }).click();
  const input = panel.getByPlaceholder(
    "例如：资产负债情况健康吗？也可以问其他标的。",
  );
  await input.fill("第一行");
  await input.press("Shift+Enter");
  await expect(input).toHaveValue("第一行\n");
  await input.fill("改问长期增长假设");
  await input.press("Enter");
  await expect.poll(() => retryPayload?.retry_from_message_id).toBe(1);
  await expect.poll(() => retryPayload?.question).toBe("改问长期增长假设");
  await expect.poll(() => retryPayload?.deep_thinking).toBe(true);
  await expect.poll(() => retryPayload?.web_search).toBe(true);

  await panel.getByRole("button", { name: "历史" }).click();
  await panel
    .getByRole("button", {
      name: "删除对话 福耀玻璃的资产负债不太乐观吗",
      exact: true,
    })
    .click();
  await expect(page.getByText("确认删除对话")).toBeVisible();
  await expect(page.getByText(/后，这段对话将无法恢复/)).toBeVisible();
  await page.getByRole("button", { name: "确认删除" }).click();
  await expect(page.getByText("确认删除对话")).toHaveCount(0);
});

test("scrolls an opened conversation to the latest message", async ({ page }) => {
  const conversation = {
    id: 20,
    instrument_id: 8,
    title: "长对话",
    latest_run_id: "run:e2e-fixture",
    latest_published_run_id: "run:e2e-fixture",
    version_outdated: false,
    status: "active",
    created_at: "2026-12-08T00:00:00",
    updated_at: "2026-12-08T00:00:00",
  };
  const messages = Array.from({ length: 18 }, (_, index) => ({
    id: index + 1,
    role: index % 2 === 0 ? "user" : "assistant",
    content_blocks: [
      {
        type: "paragraph",
        text: `第 ${index + 1} 条消息。`.repeat(8),
      },
    ],
    valuation_run_id: "run:e2e-fixture",
    selected_ref: "",
    explanation_modes: [],
    grounding_status: "",
    skill_name: "valuation-explain",
    skill_version: "1.0.0",
    context_manifest_path: "",
    context_manifest_sha256: "",
    prompt_sha256: "",
    explanation_sha256: "",
    model_name: "deepseek-flash",
    model_version: "deepseek-flash",
    input_tokens: 0,
    output_tokens: 0,
    first_token_ms: null,
    stream_duration_ms: null,
    status: "completed",
    error_code: null,
    created_at: "2026-12-08T00:00:00",
  }));
  await page.route("**/api/v1/instruments/*/ask-codex/conversations", (route) =>
    route.fulfill({ json: [conversation] }),
  );
  await page.route(
    "**/api/v1/instruments/*/ask-codex/conversations/20",
    (route) => route.fulfill({ json: { conversation, messages } }),
  );

  await page.goto("/valuations/103?profile=balanced");
  await page.getByRole("button", { name: "展开问 AI" }).click();
  const panel = page.getByRole("dialog", { name: "问 AI" });
  const scrollbar = panel.locator(".ask-float-scroll .n-scrollbar-container");
  await expect(scrollbar).toBeVisible();
  await expect
    .poll(() =>
      scrollbar.evaluate(
        (element) =>
          element.scrollHeight - element.scrollTop - element.clientHeight,
      ),
    )
    .toBeLessThan(8);
  const roundDots = panel.locator(".ask-round-jump");
  await expect(roundDots).toHaveCount(9);
  await roundDots.first().hover();
  await expect(
    page.locator(".n-tooltip").filter({ hasText: "第 1 条消息" }),
  ).toBeVisible();
  await expect(roundDots.first().locator(".ask-round-dot")).toHaveCSS(
    "transform",
    "matrix(1.7, 0, 0, 1.7, 0, 0)",
  );
  await roundDots.first().click();
  await expect
    .poll(() => scrollbar.evaluate((element) => element.scrollTop))
    .toBeLessThan(20);
});
