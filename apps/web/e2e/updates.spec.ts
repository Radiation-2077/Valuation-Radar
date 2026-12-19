import { expect, test } from "./support/test";

test("uses readable execution workflow text in light mode", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/updates");

  const firstStep = page.locator(".schedule-summary .n-step").first();
  await expect(firstStep.locator(".n-step-content-header__title")).toHaveCSS(
    "color",
    "rgb(32, 52, 63)",
  );
  await expect(firstStep.locator(".n-step-content__description")).toHaveCSS(
    "color",
    "rgb(63, 89, 102)",
  );
});

test("shows schedule controls and update history", async ({ page }) => {
  await page.goto("/updates");

  await expect(page.getByRole("heading", { name: "数据更新与运行状态" })).toBeVisible();
  await expect(page.locator(".latest-task-tag")).toContainText("最近任务：");
  await expect(page.getByText("DATA OPERATIONS / 02")).toHaveCount(0);
  await expect(page.getByText("让排名停留在最近一次收盘。")).toHaveCount(0);
  await expect(page.getByText("收盘后更新设置")).toBeVisible();
  await expect(page.getByRole("heading", { name: "DeepSeek API 直连" })).toBeVisible();
  await expect(page.getByLabel("DeepSeek API Token")).toBeVisible();
  await expect(page.getByText("••••9abc", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "保存 DeepSeek 配置" })).toBeVisible();
  await expect(
    page.locator(".n-form-item").filter({ hasText: "更新频率" }).locator(".n-select"),
  ).toBeVisible();
  await expect(
    page.locator(".n-form-item").filter({ hasText: "执行时间" }).locator(".n-time-picker"),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "保存设置" })).toBeVisible();
  await expect(
    page.getByRole("button", { name: /立即刷新行情|已有任务执行中/ }),
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: /任务记录/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "清除所有" })).toBeVisible();

  const headers = await page
    .locator(".jobs-panel .n-data-table thead th")
    .allInnerTexts();
  expect(headers.map((value) => value.trim())).toEqual([
    "ID",
    "任务",
    "标的",
    "任务状态",
    "阶段",
    "详情",
  ]);
  await expect(page.locator(".jobs-panel .n-data-table-expand-trigger")).toHaveCount(0);

  const revaluationRow = page
    .locator(".n-data-table-tr")
    .filter({ hasText: "#1000" })
    .first();
  await expect(revaluationRow).toContainText("重新估值");
  await expect(page.getByText("任务事件流")).toHaveCount(0);
  await revaluationRow.getByRole("button", { name: "查看任务 #1000 详情" }).click();
  const dialog = page.locator(".job-detail-drawer");
  await expect(dialog).toContainText("宁德时代 · 任务 #1000");
  await expect(page.getByText("任务事件流")).toHaveCount(0);
  await expect(page.getByText("模型调用进度")).toHaveCount(0);
  await expect(page.locator(".job-stage-card")).toBeVisible();
  await expect(page.getByText("AI 当前动作")).toBeVisible();
  await expect(page.getByRole("button", { name: "运行证据" })).toHaveCount(0);
  await expect(page.getByText("估值依据与计算过程", { exact: true })).toBeVisible();
  await expect(page.getByText("血缘与诊断", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "刷新 Debug" })).toBeVisible();
  await expect(page.getByText("模型实时输出")).toHaveCount(0);
  const closeButton = dialog.locator(".n-drawer-header__close");
  await expect(closeButton).toBeVisible();
  await closeButton.click();
  await expect(dialog).toHaveCount(0);
});

test("saves DeepSeek token from the updates settings panel", async ({ page }) => {
  let patched: Record<string, unknown> | null = null;
  await page.route("**/api/v1/ai-settings/deepseek", async (route) => {
    if (route.request().method() !== "PATCH") {
      return route.fallback();
    }
    patched = route.request().postDataJSON() as Record<string, unknown>;
    return route.fulfill({
      json: {
        provider: "deepseek",
        base_url: "https://api.deepseek.com",
        model: "deepseek-flash",
        judgment_model: "deepseek-v4-pro",
        configured: true,
        token_hint: "••••5678",
        managed_by: "panel",
        updated_at: "2026-12-08T10:00:00Z",
      },
    });
  });

  await page.goto("/updates");
  await page
    .locator(".ai-settings-token-item input")
    .fill("sk-panel-test-5678");
  await page.getByRole("button", { name: "保存 DeepSeek 配置" }).click();

  await expect
    .poll(() => patched?.token)
    .toBe("sk-panel-test-5678");
  expect(patched?.model).toBe("deepseek-flash");
  expect(patched?.judgment_model).toBe("deepseek-flash");
  await expect(page.getByText("••••5678", { exact: true })).toBeVisible();
});

test("shows ten rows by default and distinguishes initial from revaluation", async ({ page }) => {
  const jobs = Array.from({ length: 12 }, (_, index) => ({
    id: 1200 - index,
    job_type: "valuation_refresh",
    trigger: "manual",
    scope: `instrument:${index + 1}`,
    status: "succeeded",
    phase: "published",
    scheduled_for: null,
    started_at: `2026-10-25T01:${String(index).padStart(2, "0")}:00`,
    finished_at: `2026-10-25T01:${String(index).padStart(2, "0")}:30`,
    error: "",
    details: {
      instrument: `滚动标的 ${index + 1}`,
      valuation_kind: index === 10 ? "initial" : "revaluation",
    },
    created_at: `2026-10-25T01:${String(index).padStart(2, "0")}:00`,
  }));
  await page.route("**/api/v1/jobs?limit=20", (route) =>
    route.fulfill({ json: { items: jobs } }),
  );

  await page.goto("/updates");
  const tableScroller = page.locator(
    ".jobs-panel .n-data-table-base-table-body .n-scrollbar-container",
  );
  await expect(tableScroller).toBeVisible();
  const dimensions = await tableScroller.evaluate((element) => ({
    clientHeight: element.clientHeight,
    scrollHeight: element.scrollHeight,
  }));
  expect(dimensions.clientHeight).toBeLessThanOrEqual(480);
  expect(dimensions.scrollHeight).toBeGreaterThan(dimensions.clientHeight);
  const headerBoxes = await page
    .locator(".jobs-panel thead th")
    .evaluateAll((cells) =>
      cells.map((cell) => {
        const box = cell.getBoundingClientRect();
        return { x: box.x, width: box.width };
      }),
    );
  const firstRowBoxes = await page
    .locator(".jobs-panel tbody tr")
    .first()
    .locator("td")
    .evaluateAll((cells) =>
      cells.map((cell) => {
        const box = cell.getBoundingClientRect();
        return { x: box.x, width: box.width };
      }),
    );
  headerBoxes.forEach((header, index) => {
    expect(firstRowBoxes[index]?.x).toBeCloseTo(header.x, 0);
    expect(firstRowBoxes[index]?.width).toBeCloseTo(header.width, 0);
  });
  const idWidth = firstRowBoxes[0]?.width ?? 0;
  const evenColumnWidths = firstRowBoxes.slice(1).map((cell) => cell.width);
  expect(idWidth).toBeLessThan((evenColumnWidths[0] ?? 0) - 20);
  expect(Math.max(...evenColumnWidths) - Math.min(...evenColumnWidths)).toBeLessThan(2);
  const headerAlignments = await page
    .locator(".jobs-panel thead th")
    .evaluateAll((cells) =>
      cells.map((cell) => getComputedStyle(cell).textAlign),
    );
  expect(headerAlignments).toEqual(Array(6).fill("center"));
  const bodyAlignments = await page
    .locator(".jobs-panel tbody tr")
    .first()
    .locator("td")
    .evaluateAll((cells) =>
      cells.map((cell) => getComputedStyle(cell).textAlign),
    );
  expect(bodyAlignments).toEqual(Array(6).fill("center"));

  const rowCount = await page.locator(".jobs-panel tbody .n-data-table-tr").count();
  expect(rowCount).toBe(12);
  const initialRow = page
    .locator(".jobs-panel .n-data-table-tr")
    .filter({ hasText: "滚动标的 11" });
  const revaluationRow = page
    .locator(".jobs-panel .n-data-table-tr")
    .filter({ hasText: "#1200" });
  await initialRow.scrollIntoViewIfNeeded();
  await expect(initialRow).toContainText("首次估值");
  await expect(revaluationRow).toContainText("重新估值");
});

test("loads every historical job while keeping the newest rows in view", async ({ page }) => {
  const jobs = Array.from({ length: 25 }, (_, index) => ({
    id: 3000 - index,
    job_type: "valuation_refresh",
    trigger: "manual",
    scope: `instrument:${index + 1}`,
    status: "succeeded",
    phase: "published",
    scheduled_for: null,
    started_at: `2026-10-25T01:${String(index).padStart(2, "0")}:00`,
    finished_at: `2026-10-25T01:${String(index).padStart(2, "0")}:30`,
    error: "",
    details: { instrument: `历史标的 ${index + 1}` },
    created_at: `2026-10-25T01:${String(index).padStart(2, "0")}:00`,
  }));
  await page.route("**/api/v1/jobs?*", (route) => {
    const url = new URL(route.request().url());
    const limit = Number(url.searchParams.get("limit") ?? 20);
    const offset = Number(url.searchParams.get("offset") ?? 0);
    return route.fulfill({
      json: {
        items: jobs.slice(offset, offset + limit),
        total: jobs.length,
        limit,
        offset,
      },
    });
  });

  await page.goto("/updates");

  await expect(page.getByRole("heading", { name: "任务记录（25）" })).toBeVisible();
  expect(await page.locator(".jobs-panel tbody .n-data-table-tr").count()).toBe(25);
  const tableScroller = page.locator(
    ".jobs-panel .n-data-table-base-table-body .n-scrollbar-container",
  );
  const dimensions = await tableScroller.evaluate((element) => ({
    clientHeight: element.clientHeight,
    scrollHeight: element.scrollHeight,
  }));
  expect(dimensions.clientHeight).toBeLessThanOrEqual(480);
  expect(dimensions.scrollHeight).toBeGreaterThan(dimensions.clientHeight);
  await expect(page.locator('.jobs-panel tbody tr').first()).toContainText("#3000");
});

test("shows publications directly without a manual review stage", async ({ page }) => {
  const baseJob = {
    job_type: "valuation_refresh",
    trigger: "manual",
    status: "succeeded",
    scheduled_for: "2026-10-25T01:00:00",
    started_at: "2026-10-25T01:00:00",
    finished_at: "2026-10-25T01:10:00",
    error: "",
    created_at: "2026-10-25T01:00:00",
  };
  await page.route("**/api/v1/jobs?limit=20", (route) =>
    route.fulfill({
      json: {
        items: [
          {
            ...baseJob,
            id: 801,
            scope: "instrument:1",
            phase: "published",
            details: {
              instrument: "已发布标的",
              published: true,
              ranking_modified: true,
            },
          },
        ],
      },
    }),
  );

  await page.goto("/updates");
  const published = page.locator(".n-data-table-tr").filter({ hasText: "#801" });
  await expect(published).toContainText("发布完成");
  await expect(page.getByText("待复核 AI 估值")).toHaveCount(0);
  await expect(page.getByText("已拒绝候选")).toHaveCount(0);
});

test("uses latest activity and shows current execution time", async ({ page }) => {
  const jobs = [
    {
      id: 902,
      job_type: "valuation_refresh",
      trigger: "manual",
      scope: "instrument:5",
      status: "interrupted",
      phase: "interrupted",
      scheduled_for: null,
      started_at: "2026-10-25T01:00:00",
      finished_at: "2026-10-25T01:05:00",
      error: "服务重启时任务仍在执行",
      details: { instrument: "较早任务", failed_phase: "valuing" },
      created_at: "2026-10-25T01:00:00",
    },
    {
      id: 901,
      job_type: "valuation_refresh",
      trigger: "manual",
      scope: "instrument:4",
      status: "succeeded",
      phase: "published",
      scheduled_for: null,
      started_at: "2026-10-25T01:10:00",
      finished_at: "2026-10-25T01:20:00",
      error: "",
      details: {
        instrument: "最近任务",
        execution_seconds: 615,
        resume_count: 2,
      },
      created_at: "2026-10-25T01:10:00",
    },
  ];
  await page.route("**/api/v1/jobs?limit=20", (route) =>
    route.fulfill({ json: { items: jobs } }),
  );

  await page.goto("/updates");
  await expect(page.locator(".schedule-summary").getByText("#901 · 发布完成")).toBeVisible();
  await page
    .getByRole("button", { name: "查看任务 #901 详情" })
    .click();
  await expect(page.locator('[data-job-duration="901"]')).toHaveText("10 分 15 秒");
  await expect(page.getByText("服务重启导致任务中断")).toHaveCount(0);
});

test("explains an interruption with its actual phase", async ({ page }) => {
  await page.route("**/api/v1/jobs?limit=20", (route) =>
    route.fulfill({
      json: {
        items: [
          {
            id: 903,
            job_type: "valuation_refresh",
            trigger: "manual",
            scope: "instrument:4",
            status: "interrupted",
            phase: "interrupted",
            scheduled_for: null,
            started_at: "2026-10-25T01:00:00",
            finished_at: "2026-10-25T01:02:05",
            error: "服务重启时任务仍在执行，已停止；可恢复后继续",
            details: {
              instrument: "香港证券ETF",
              failed_phase: "validating",
              interruption_kind: "service_restart",
              execution_seconds: 125,
            },
            created_at: "2026-10-25T01:00:00",
          },
        ],
      },
    }),
  );

  await page.goto("/updates");
  await expect(page.getByText("服务重启导致任务中断", { exact: true })).toBeVisible();
  await expect(
    page.getByText("任务在发布校验阶段中断，本次执行 2 分 5 秒；可点击“重新开始”。"),
  ).toBeVisible();
});

test("shows blocked updates as recoverable data failures", async ({ page }) => {
  await page.route("**/api/v1/jobs?limit=20", (route) =>
    route.fulfill({
      json: {
        items: [
          {
            id: 904,
            job_type: "valuation_refresh",
            trigger: "manual",
            scope: "instrument:4",
            status: "blocked",
            phase: "blocked",
            scheduled_for: null,
            started_at: "2026-10-25T01:00:00",
            finished_at: "2026-10-25T01:02:05",
            error: "本次必需行情未取得",
            error_code: "incomplete_batch",
            error_json: {
              error_code: "incomplete_batch",
              message: "本次必需行情未取得",
              attempt_ids: [11, 12],
            },
            details: {
              instrument: "香港证券ETF",
              failed_phase: "valuing",
              attempt_ids: [11, 12],
            },
            created_at: "2026-10-25T01:00:00",
          },
        ],
      },
    }),
  );

  await page.goto("/updates");
  await expect(page.getByText("本次更新受阻", { exact: true })).toBeVisible();
  await expect(page.getByText("本次必需行情未取得")).toBeVisible();
  await page
    .getByRole("button", { name: "查看任务 #904 详情" })
    .click();
  await expect(page.getByRole("button", { name: "重新开始任务 #904" })).toBeVisible();
});

test("restarts an interrupted AI valuation job with fresh state", async ({ page }) => {
  let currentJob: Record<string, unknown> & {
    details: Record<string, unknown>;
  } = {
    id: 808,
    job_type: "valuation_refresh",
    trigger: "manual",
    scope: "instrument:4",
    status: "interrupted",
    phase: "interrupted",
    scheduled_for: null,
    started_at: "2026-10-25T01:00:00",
    finished_at: "2026-10-25T01:16:00",
    error: "服务重启导致任务中断，可恢复后重新执行",
    details: { instrument: "香港证券ETF", failed_phase: "valuing" },
    created_at: "2026-10-25T01:00:00",
  };
  const resumedJob = {
    ...currentJob,
    status: "queued",
    phase: "queued",
    scheduled_for: "2026-10-26T01:00:00",
    started_at: null,
    finished_at: null,
    error: "",
    details: {
      instrument: "香港证券ETF",
      data_policy: "refresh_evidence",
      debug_events: [
        {
          at: "2026-10-26T01:00:00.000Z",
          phase: "queued",
          message: "任务已重新开始，等待 worker 执行",
        },
      ],
    },
    created_at: "2026-10-26T01:00:00",
  };

  await page.route("**/api/v1/jobs?limit=20", (route) =>
    route.fulfill({ json: { items: [currentJob] } }),
  );
  await page.route("**/api/v1/jobs/808/resume", (route) => {
    currentJob = resumedJob;
    return route.fulfill({
      status: 202,
      json: resumedJob,
    });
  });
  await page.route("**/api/v1/jobs/808/debug", (route) =>
    route.fulfill({
      json: {
        job: currentJob,
        events: currentJob.details.debug_events ?? [],
        ai_runs: [],
        current_action: "任务已重新开始，等待执行",
        ai_events: [],
      },
    }),
  );

  await page.goto("/updates");
  const row = page.locator(".n-data-table-tr").filter({ hasText: "#808" });
  await expect(row).toContainText("已中断");
  await row.getByRole("button", { name: "查看任务 #808 详情" }).click();
  await page.getByRole("button", { name: "重新开始任务 #808" }).click();

  await expect(page.getByText("任务 #808 已重新开始")).toBeVisible();
  await expect(page.locator(".job-detail-drawer")).toContainText("排队中");
  await expect(page.locator('[data-job-duration="808"]')).toHaveText("等待中");
  await expect(page.getByText("上一次运行记录")).toHaveCount(0);
});

test("confirms a running job deletion in one modal", async ({ page }) => {
  let deleteCalls = 0;
  const runningJob = {
    id: 804,
    job_type: "valuation_refresh",
    trigger: "manual",
    scope: "instrument:4",
    status: "running",
    phase: "valuing",
    scheduled_for: null,
    started_at: "2026-10-25T01:00:00",
    finished_at: null,
    error: "",
    details: { instrument: "香港证券ETF" },
    created_at: "2026-10-25T01:00:00",
  };
  await page.route("**/api/v1/jobs?limit=20", (route) =>
    route.fulfill({ json: { items: [runningJob] } }),
  );
  await page.route("**/api/v1/jobs/804", (route) => {
    deleteCalls += 1;
    return route.fulfill({
      json: { job_id: 804, deleted: true, terminated: true },
    });
  });

  await page.goto("/updates");
  await page
    .getByRole("button", { name: "查看任务 #804 详情" })
    .click();
  await page.getByRole("button", { name: "删除任务 #804" }).click();
  await expect(page.getByText("确认删除任务", { exact: true })).toBeVisible();
  await expect(page.getByText("确认后会请求取消当前任务并删除任务记录")).toBeVisible();
  await expect(page.getByText("此操作不可恢复，确定永久删除吗？")).toBeVisible();
  expect(deleteCalls).toBe(0);

  await page.getByRole("button", { name: "确认删除", exact: true }).click();
  await expect.poll(() => deleteCalls).toBe(1);
  await expect(page.getByText("任务 #804 已终止并删除")).toBeVisible();
});

test("shows live elapsed time and stable parallel debug streams", async ({ page }) => {
  const startedAt = new Date(Date.now() - 5_000).toISOString();
  const job = {
    id: 999,
    job_type: "valuation_refresh",
    trigger: "manual",
    scope: "instrument:2",
    status: "running",
    phase: "valuing",
    scheduled_for: "2026-10-22T01:00:00",
    started_at: startedAt,
    finished_at: null,
    error: "",
    details: { instrument: "测试标的", valuation_kind: "revaluation" },
    created_at: "2026-10-22T01:00:00",
  };
  let debugCalls = 0;

  await page.route("**/api/v1/jobs?limit=20", (route) =>
    route.fulfill({ json: { items: [job] } }),
  );
  await page.route("**/api/v1/jobs/999/debug", async (route) => {
    debugCalls += 1;
    const events = Array.from({ length: Math.min(debugCalls + 1, 12) }, (_, index) => ({
      at: `2026-10-22T01:00:${String(index).padStart(2, "0")}.000Z`,
      phase: "valuing",
      message: `实时事件 ${index + 1}`,
    }));
    const milestoneStart = Math.max(0, debugCalls - 3);
    const aiEvents = Array.from(
      { length: Math.min(debugCalls, 3) },
      (_, index) => ({
        sequence: milestoneStart + index + 1,
        kind: index % 2 === 0 ? "info" : "success",
        message: `DeepSeek API 调用事件 ${milestoneStart + index + 1}`,
      }),
    );
    await route.fulfill({
      json: {
        job,
        events,
        ai_runs: [
          {
            id: 1,
            status: "completed",
            model: "deepseek-flash",
            cli_version: "",
            exit_code: -3,
            prompt_path: "",
            output_path: "",
            stderr: "",
            metadata: {
              provider: "deepseek",
              endpoint: "chat/completions",
            },
            started_at: startedAt,
            finished_at: startedAt,
            token_usage: {
              input_tokens: 1200,
              cached_input_tokens: 900,
              output_tokens: 80,
              reasoning_output_tokens: 20,
            },
            cost_estimate: {
              model: "deepseek-flash",
              period: "off_peak",
              period_label: "低谷时段",
              amount_usd: 0.008,
              amount_cny: 0.0568,
              usd_cny_rate: 7.1,
              fx_source: "macro:test",
              cache_hit_input_usd_per_million: 0.003,
              cache_miss_input_usd_per_million: 0.15,
              output_usd_per_million: 0.6,
            },
          },
          {
            id: 2,
            status: "running",
            model: "deepseek-flash",
            cli_version: "",
            exit_code: null,
            prompt_path: "",
            output_path: "",
            stderr: "",
            metadata: {
              provider: "deepseek",
              endpoint: "chat/completions",
            },
            started_at: startedAt,
            finished_at: null,
            token_usage: {
              input_tokens: 300,
              cached_input_tokens: 200,
              output_tokens: 30,
              reasoning_output_tokens: 10,
            },
            cost_estimate: {
              model: "deepseek-flash",
              period: "off_peak",
              period_label: "低谷时段",
              amount_usd: 0.003,
              amount_cny: 0.0213,
              usd_cny_rate: 7.1,
              fx_source: "macro:test",
              cache_hit_input_usd_per_million: 0.003,
              cache_miss_input_usd_per_million: 0.15,
              output_usd_per_million: 0.6,
            },
          },
        ],
        current_action: `正在核验第 ${debugCalls} 批数据`,
        ai_events: aiEvents,
      },
    });
  });

  await page.goto("/updates");
  await expect(page.getByText("重新估值", { exact: true })).toBeVisible();
  await expect(page.getByText("#999", { exact: true })).toBeVisible();
  await expect(page.getByText("测试标的", { exact: true })).toBeVisible();
  await page
    .getByRole("button", { name: "查看任务 #999 详情" })
    .click();
  const duration = page.locator('[data-job-duration="999"]');
  await expect(duration).toBeVisible();
  const initialDuration = Number.parseInt((await duration.innerText()).replace(/\D/g, ""), 10);
  await page.waitForTimeout(1_200);
  const nextDuration = Number.parseInt((await duration.innerText()).replace(/\D/g, ""), 10);
  expect(nextDuration).toBeGreaterThan(initialDuration);

  await expect(page.getByText("AI 当前动作")).toBeVisible();
  await expect(page.locator(".job-stage-card")).toContainText("执行阶段");
  await expect(page.locator(".job-stage-item.is-process")).toContainText(
    "AI 判断",
  );
  await expect(page.locator(".job-stage-heading")).toContainText("AI 等待");
  await expect(page.getByText("模型调用进度", { exact: true })).toHaveCount(0);
  await expect(page.getByText("模型会话", { exact: true })).toHaveCount(0);
  await expect(page.getByText("DeepSeek 用量与费用", { exact: true })).toBeVisible();
  await expect(page.getByText("低谷时段", { exact: true })).toBeVisible();
  await expect(page.getByText("折合人民币", { exact: true })).toBeVisible();
  await expect(page.getByText("¥0.08", { exact: true })).toBeVisible();
  const usageCard = page.locator(".ai-usage-card");
  const usageHeading = usageCard.locator(".ai-usage-heading");
  const usageNote = usageCard.locator(".ai-usage-note");
  const [cardBox, headingBox, noteBox] = await Promise.all([
    usageCard.boundingBox(),
    usageHeading.boundingBox(),
    usageNote.boundingBox(),
  ]);
  expect(cardBox).not.toBeNull();
  expect(headingBox).not.toBeNull();
  expect(noteBox).not.toBeNull();
  const topGap = headingBox!.y - cardBox!.y;
  const bottomGap = cardBox!.y + cardBox!.height - (noteBox!.y + noteBox!.height);
  expect(Math.abs(topGap - bottomGap)).toBeLessThan(8);
  if ((page.viewportSize()?.width ?? 0) > 960) {
    expect(cardBox!.height).toBeLessThan(150);
  }
  await expect(page.getByText("共 2 次调用", { exact: true })).toBeVisible();
  await expect(page.getByText("模型运行", { exact: false })).toHaveCount(0);
  await expect(page.getByText("输入 Token", { exact: true })).toBeVisible();
  await expect(page.getByText("1,500", { exact: true })).toBeVisible();
  await expect(page.getByText("模型实时输出")).toHaveCount(0);
  const refreshButton = page.getByRole("button", { name: "刷新 Debug" });
  await expect(refreshButton).toBeVisible();
  if ((page.viewportSize()?.width ?? 0) > 960) {
    const stageTops = await page
      .locator(".job-stage-item")
      .evaluateAll((items) =>
        items.map((item) => Math.round(item.getBoundingClientRect().top)),
      );
    expect(new Set(stageTops).size).toBe(1);
  }
  const callsBefore = debugCalls;
  await expect.poll(() => debugCalls).toBeGreaterThan(callsBefore + 1);
  await expect(page.locator(".job-stage-heading")).toContainText("AI 等待");
});

test("creates a manual refresh job without secure-context randomUUID", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(globalThis.crypto, "randomUUID", {
      configurable: true,
      value: undefined,
    });
  });
  let idempotencyKey = "";
  await page.route("**/api/v1/jobs?limit=20", (route) =>
    route.fulfill({ json: { items: [] } }),
  );
  await page.route("**/api/v1/jobs", async (route) => {
    if (route.request().method() !== "POST") {
      await route.continue();
      return;
    }
    idempotencyKey = route.request().headers()["idempotency-key"] ?? "";
    await route.fulfill({
      status: 202,
      json: {
        id: 1000,
        job_type: "market_refresh",
        trigger: "manual",
        scope: "all",
        status: "queued",
        phase: "queued",
        scheduled_for: new Date().toISOString(),
        started_at: null,
        finished_at: null,
        error: "",
        details: {},
        created_at: new Date().toISOString(),
      },
    });
  });

  await page.goto("/updates");
  expect(await page.evaluate(() => typeof globalThis.crypto.randomUUID)).toBe("undefined");
  await page.getByRole("button", { name: "立即刷新行情" }).click();
  await expect.poll(() => idempotencyKey).toMatch(/^manual-\d+-/);
});

test("uses a distinct debug layout for market refresh jobs", async ({ page }) => {
  const job = {
    id: 1001,
    job_type: "market_refresh",
    trigger: "manual",
    scope: "all",
    status: "succeeded",
    phase: "completed",
    scheduled_for: "2026-10-22T01:00:00",
    started_at: "2026-10-22T01:00:01",
    finished_at: "2026-10-22T01:00:20",
    error: "",
    details: {
      listings: 2,
      quotes_fetched: 2,
      quotes_saved: 1,
      quotes_unchanged: 1,
      macro_observations: 3,
      ranking_runs: 3,
      latest_quote_at: "2026-10-22T01:00:10",
      errors: [],
    },
    created_at: "2026-10-22T01:00:00",
  };
  await page.route("**/api/v1/jobs?limit=20", (route) =>
    route.fulfill({ json: { items: [job] } }),
  );
  await page.route("**/api/v1/jobs/1001/debug", (route) =>
    route.fulfill({
      json: {
        job,
        events: [
          {
            at: "2026-10-22T01:00:01.000Z",
            phase: "fetching",
            message: "开始抓取最新行情",
          },
        ],
        ai_runs: [],
        current_action: "任务已完成",
        ai_events: [],
      },
    }),
  );

  await page.goto("/updates");
  const row = page.locator(".n-data-table-tr").filter({ hasText: "行情刷新" }).first();
  await expect(row).toBeVisible();
  await expect(row).toContainText("行情刷新");
  await row.getByRole("button", { name: "查看任务 #1001 详情" }).click();
  await expect(page.locator(".job-detail-drawer")).toContainText("全市场 · 任务 #1001");
  await expect(page.getByText("刷新结果", { exact: true })).toBeVisible();
  await expect(page.getByText(/^有效行情/)).toBeVisible();
  await expect(page.getByText("AI 当前动作", { exact: true })).toHaveCount(0);
  await expect(page.getByText("模型调用事件", { exact: true })).toHaveCount(0);
});

test("opens one task detail drawer at a time and closes from the top-right x", async ({ page }) => {
  const makeJob = (id: number, instrument: string) => ({
    id,
    job_type: "valuation_refresh",
    trigger: "manual",
    scope: `instrument:${id}`,
    status: "succeeded",
    phase: "published",
    scheduled_for: null,
    started_at: "2026-10-24T01:00:00",
    finished_at: "2026-10-24T01:01:00",
    error: "",
    details: { instrument },
    created_at: "2026-10-24T01:00:00",
  });
  const jobs = [makeJob(998, "测试标的甲"), makeJob(999, "测试标的乙")];
  await page.route("**/api/v1/jobs?limit=20", (route) =>
    route.fulfill({ json: { items: jobs } }),
  );
  for (const job of jobs) {
    await page.route(`**/api/v1/jobs/${job.id}/debug`, (route) =>
      route.fulfill({
        json: {
          job,
          events: [],
          ai_runs: [],
          current_action: "AI 执行完成",
          ai_events: [],
        },
      }),
    );
  }

  await page.goto("/updates");
  await expect(page.locator(".n-data-table-expand-trigger")).toHaveCount(0);
  await expect(page.locator(".job-detail-drawer")).toHaveCount(0);

  await page.getByRole("button", { name: "查看任务 #998 详情" }).click();
  let dialog = page.locator(".job-detail-drawer");
  await expect(dialog).toContainText("测试标的甲 · 任务 #998");
  await expect.poll(async () => (await dialog.boundingBox())?.y).toBe(64);
  const closeButton = dialog.locator(".n-drawer-header__close");
  const buttonBox = await closeButton.boundingBox();
  const dialogBox = await dialog.boundingBox();
  expect(buttonBox).not.toBeNull();
  expect(dialogBox).not.toBeNull();
  expect(buttonBox!.x).toBeGreaterThan(dialogBox!.x + dialogBox!.width * 0.85);

  await closeButton.click();
  await expect(page.locator(".job-detail-drawer")).toHaveCount(0);
  await page.getByRole("button", { name: "查看任务 #999 详情" }).click();
  dialog = page.locator(".job-detail-drawer");
  await expect(dialog).toContainText("测试标的乙 · 任务 #999");
  await dialog.locator(".n-drawer-header__close").click();
  await expect(page.locator(".job-detail-drawer")).toHaveCount(0);
});
