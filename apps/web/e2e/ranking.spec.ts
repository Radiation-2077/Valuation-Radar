import { expect, test } from "./support/test";
import { rankingFixture } from "./support/apiFixtures";

test("constrains thesis hover tooltip width", async ({ page }) => {
  const payload = rankingFixture("balanced");
  const topThree = payload.top_three as Array<Record<string, unknown>>;
  for (const item of topThree) {
    item.thesis = "这是一段用于验证悬浮提示宽度的长文本。".repeat(40);
  }
  await page.route("**/api/v1/rankings*", (route) =>
    route.fulfill({ json: payload }),
  );

  await page.goto("/");
  await page.locator(".top-thesis").first().hover();
  const tooltip = page.locator(".n-tooltip").last();
  await expect(tooltip).toBeVisible();
  const box = await tooltip.boundingBox();
  const viewportWidth = page.viewportSize()?.width ?? 1280;
  expect(box).not.toBeNull();
  expect(box!.width).toBeLessThanOrEqual(
    Math.min(520, viewportWidth - 32) + 1,
  );
});

test("switches risk profile and opens a valuation detail", async ({ page }) => {
  await page.goto("/");

  await expect(page.getByRole("heading", { name: "性价比 Top3" })).toBeVisible();
  await expect(page.getByText("DECISION SYSTEM / LIVE RANK")).toHaveCount(0);
  await expect(page.getByText("把估值结论，压缩成可执行的排序。")).toHaveCount(0);
  await expect(page.locator(".dashboard-stale-tag")).toBeVisible();
  await expect(page.getByText("排名计算")).toHaveCount(0);
  await expect(page.getByText("最新估值")).toHaveCount(0);
  await expect(page.getByText("最新行情")).toHaveCount(0);
  await expect(page.getByText("排序单元")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "性价比 Top3" })).toHaveCount(1);
  await expect(page.locator(".top-card")).toHaveCount(3);
  await expect(page.locator(".top-card.rank-1")).toHaveCount(1);
  await expect(page.locator(".top-card.rank-2")).toHaveCount(1);
  await expect(page.locator(".top-card.rank-3")).toHaveCount(1);
  const topCardBoxes = await page.locator(".top-card").evaluateAll((cards) =>
    cards.map((card) => card.getBoundingClientRect().height),
  );
  expect(Math.max(...topCardBoxes) - Math.min(...topCardBoxes)).toBeLessThan(1);
  await expect(page.locator(".top-thesis").first()).toHaveCSS("-webkit-line-clamp", "4");
  await page.locator(".top-thesis").first().hover();
  await page.waitForTimeout(800);
  await expect(page.locator(".n-tooltip")).toHaveCount(0);
  await expect(page.getByRole("table").first()).toBeVisible();

  const aggressiveButton = page.getByRole("button", { name: "进取", exact: true });
  await expect(page.locator(".profile-switcher").getByRole("button")).toHaveCount(3);
  await aggressiveButton.click();
  await page.waitForSelector(".profile-slide-left-enter-active");
  await expect(page.locator(".n-spin")).toHaveCount(0);
  await expect(page).toHaveURL(/profile=aggressive/);
  await expect(aggressiveButton).toHaveAttribute("aria-pressed", "true");
  await expect(
    page.locator(".dashboard-meta .n-tag").filter({ hasText: "以预期收益为主" }),
  ).toBeVisible();
  await expect(
    page.locator(".dashboard-meta .n-tag").filter({ hasText: "收益 40%" }),
  ).toBeVisible();

  const firstCard = page.locator(".top-card").first();
  await expect(firstCard).toContainText("宁德时代");
  await firstCard.click();

  await expect(page).toHaveURL(/profile=aggressive/);
  await expect(page).toHaveURL(/\/valuations\/\d+/);
  await expect(page.locator(".detail-panel")).toBeVisible();
  const backBar = page.locator(".detail-backbar");
  const initialBackBarBox = await backBar.boundingBox();
  expect(initialBackBarBox).not.toBeNull();
  expect(initialBackBarBox!.height).toBeCloseTo(40, 0);
  await expect(page.locator(".detail-panel h1")).toContainText("宁德时代");
  await expect(page.locator(".detail-panel h1")).toHaveCSS("font-size", "36px");
  await expect(page.locator(".detail-panel .detail-title")).toHaveCSS("margin-top", "8px");
  await expect(page.locator(".detail-panel .detail-thesis")).toHaveCSS(
    "-webkit-line-clamp",
    "3",
  );
  await expect(page.locator(".detail-panel .detail-thesis")).toHaveCSS("max-width", "760px");
  await expect(page.locator(".detail-panel .detail-thesis")).toHaveCSS("margin-top", "10px");
  await expect(page.locator(".detail-panel .detail-thesis")).toHaveCSS("line-height", "30.4px");
  await expect(page.locator(".detail-panel .detail-company-intro")).toHaveCSS(
    "-webkit-line-clamp",
    "3",
  );
  await expect(page.getByText("估值假设模拟", { exact: true })).toBeVisible();
  await expect(page.locator(".assumption-control")).toHaveCount(2);
  await expect(page.getByText("中性目标", { exact: true }).last()).toBeVisible();
  const assumptionHeading = page.locator(".assumption-heading h2");
  const reportHeading = page.locator(".report-section-body h2").first();
  expect(
    await assumptionHeading.evaluate(
      (heading) => getComputedStyle(heading).fontSize,
    ),
  ).toBe(
    await reportHeading.evaluate(
      (heading) => getComputedStyle(heading).fontSize,
    ),
  );
  const assumptionBox = await page.locator(".assumption-editor").boundingBox();
  const reportStackBox = await page.locator(".report-section-stack").boundingBox();
  expect(assumptionBox).not.toBeNull();
  expect(reportStackBox).not.toBeNull();
  expect(assumptionBox!.y).toBeGreaterThanOrEqual(
    reportStackBox!.y + reportStackBox!.height,
  );
  const detailHeroBox = await page.locator(".detail-panel .detail-hero").boundingBox();
  const firstMetricCardBox = await page
    .locator(".detail-panel .n-statistic")
    .first()
    .locator("xpath=ancestor::*[contains(@class, 'n-card')][1]")
    .boundingBox();
  expect(detailHeroBox).not.toBeNull();
  expect(firstMetricCardBox).not.toBeNull();
  const heroToMetricsGap =
    firstMetricCardBox!.y - (detailHeroBox!.y + detailHeroBox!.height);
  expect(heroToMetricsGap).toBeGreaterThanOrEqual(20);
  expect(heroToMetricsGap).toBeLessThanOrEqual(22);
  const fairRangeValue = page
    .locator(".detail-panel .n-statistic")
    .filter({ hasText: "合理区间" })
    .locator(".n-statistic-value__content");
  await expect(fairRangeValue).toHaveText("¥320–400");
  expect((await fairRangeValue.boundingBox())!.height).toBeLessThan(40);
  const decisionDashboard = page.locator(".n-card").filter({
    has: page.getByRole("heading", { name: "决策仪表盘", exact: true }),
  });
  await expect(decisionDashboard.locator(".metric-gauge")).toHaveCount(4);
  await expect(decisionDashboard.getByText("A 股与 H 股分开评估")).toHaveCount(0);
  await expect(
    decisionDashboard.getByRole("heading", { name: "A 股 300750.SZ", exact: true }),
  ).toHaveCount(0);
  await expect(decisionDashboard.getByText(/较 ¥360 中枢折价/)).toHaveCount(0);
  const qualityCard = page.locator(".n-card").filter({
    has: page.getByRole("heading", { name: /一、标的质地/ }),
  });
  const businessCard = page.locator(".n-card").filter({
    has: page.getByRole("heading", { name: "公司业务与护城河" }),
  });
  const decisionDashboardBox = await decisionDashboard.boundingBox();
  const businessCardBox = await businessCard.boundingBox();
  const qualityCardBox = await qualityCard.boundingBox();
  expect(decisionDashboardBox).not.toBeNull();
  expect(businessCardBox).not.toBeNull();
  expect(qualityCardBox).not.toBeNull();
  expect(businessCardBox!.y - (decisionDashboardBox!.y + decisionDashboardBox!.height)).toBeCloseTo(
    20,
    0,
  );
  expect(qualityCardBox!.y - (businessCardBox!.y + businessCardBox!.height)).toBeCloseTo(
    20,
    0,
  );
  await qualityCard.locator(".report-block-stack").first().waitFor();
  const qualitySpacing = await qualityCard.evaluate((card) => {
    const title = card.querySelector("h2");
    const blockStack = card.querySelector(".report-block-stack");
    const blockItems = blockStack ? [...blockStack.children] : [];
    return {
      titleToContent:
        title && blockStack
          ? blockStack.getBoundingClientRect().top - title.getBoundingClientRect().bottom
          : null,
      blockGaps: blockItems
        .slice(1)
        .map(
          (item, index) =>
            item.getBoundingClientRect().top - blockItems[index].getBoundingClientRect().bottom,
        ),
    };
  });
  expect(qualitySpacing.titleToContent).toBeCloseTo(20, 0);
  for (const gap of qualitySpacing.blockGaps) expect(gap).toBeCloseTo(20, 0);
  const reportTableBorderBottom = await qualityCard
    .locator(".table-shell")
    .first()
    .evaluate((element) => getComputedStyle(element).borderBottomWidth);
  expect(reportTableBorderBottom).toBe("1px");
  const qualityScorecard = qualityCard.locator(".table-shell").first();
  await expect(qualityScorecard.locator("thead")).toHaveCount(0);
  await expect(qualityScorecard.locator("tbody tr")).toHaveCount(5);
  await expect(qualityScorecard.locator("tbody tr").first().locator("td")).toHaveCount(2);
  await expect(qualityScorecard.getByText("经营现金流 / 净利润")).toHaveCount(0);
  await expect(qualityCard.locator(".score-row")).toHaveCount(5);
  await expect(
    qualityScorecard.locator("tbody .n-ellipsis").first(),
  ).toHaveCSS("-webkit-line-clamp", "1");
  await expect(
    page.locator(".table-shell").filter({ hasText: "对应溢价" }).locator(".n-ellipsis"),
  ).toHaveCount(0);
  const cycleSignalGap = await page
    .locator(".detail-panel h3")
    .filter({ hasText: "周期位置信号" })
    .evaluate((heading) => {
      const table = heading.parentElement?.nextElementSibling?.querySelector(".table-shell");
      return table
        ? table.getBoundingClientRect().top - heading.getBoundingClientRect().bottom
        : null;
    });
  expect(cycleSignalGap).toBeCloseTo(20, 0);
  await expect(page.getByRole("heading", { name: "决策仪表盘" })).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "公司业务与护城河" }),
  ).toBeVisible();
  await expect(page.getByText("怎么赚钱", { exact: true })).toBeVisible();
  await expect(page.getByText("护城河在哪里", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: /一、标的质地/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: /二、产业周期定位/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: /三、跨市场校正/ })).toBeVisible();
  await expect(
    page.getByRole("heading", { name: /A\/H 溢价分解：/ }),
  ).toBeVisible();
  const premiumDonut = page.locator(".detail-panel .premium-donut-chart").first();
  const premiumDonutBox = await premiumDonut.boundingBox();
  const premiumDonutCanvasBox = await premiumDonut.locator("canvas").boundingBox();
  expect(premiumDonutBox).not.toBeNull();
  expect(premiumDonutCanvasBox).not.toBeNull();
  expect(Math.abs(premiumDonutBox!.width - premiumDonutCanvasBox!.width)).toBeLessThan(1);
  expect(Math.abs(premiumDonutBox!.height - premiumDonutCanvasBox!.height)).toBeLessThan(1);
  const premiumDonutLabel = await premiumDonut.getAttribute("aria-label");
  for (const label of ["贴现率差", "市场分割与筹码", "股息税差", "残余（真实相对贵贱）"]) {
    expect(premiumDonutLabel).toContain(label);
  }
  if (page.viewportSize()!.width > 720) expect(premiumDonutBox!.width).toBeGreaterThan(450);
  const rangePositionChart = page.locator(".detail-panel .range-position-chart").last();
  await expect(rangePositionChart).toContainText("合理区间");
  await expect(rangePositionChart.locator(".range-position-status")).toContainText("现价");
  const markerLabels = rangePositionChart.locator(".range-position-marker-label");
  await expect(markerLabels).toHaveCount(4);
  const currentMarkerColor = await rangePositionChart
    .locator("[data-marker-role='current']")
    .getAttribute("data-marker-color");
  const accentColor = await page.evaluate(() =>
    getComputedStyle(document.documentElement)
      .getPropertyValue("--ui-chart-accent")
      .trim(),
  );
  expect(currentMarkerColor).toBe(accentColor);
  const markerBoxes = await markerLabels.evaluateAll((labels) =>
    labels.map((label) => {
      const rect = label.getBoundingClientRect();
      return { left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom };
    }),
  );
  const chartBox = await rangePositionChart.boundingBox();
  expect(chartBox).not.toBeNull();
  for (const box of markerBoxes) {
    expect(box.left).toBeGreaterThanOrEqual(chartBox!.x);
    expect(box.right).toBeLessThanOrEqual(chartBox!.x + chartBox!.width + 0.5);
  }
  for (let left = 0; left < markerBoxes.length; left += 1) {
    for (let right = left + 1; right < markerBoxes.length; right += 1) {
      const horizontal =
        markerBoxes[left].right > markerBoxes[right].left &&
        markerBoxes[right].right > markerBoxes[left].left;
      const vertical =
        markerBoxes[left].bottom > markerBoxes[right].top &&
        markerBoxes[right].bottom > markerBoxes[left].top;
      expect(horizontal && vertical).toBe(false);
    }
  }
  await expect(rangePositionChart).toContainText("正常化 EPS");
  expect(await rangePositionChart.getAttribute("data-scenarios")).toContain("¥320");
  await expect(page.getByRole("heading", { name: /估值情景对比/ })).toHaveCount(0);
  expect(await rangePositionChart.getAttribute("data-position")).toMatch(/^(low|fair|high)$/);
  await expect(page.getByRole("heading", { name: /A 股估值/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: /H 股估值/ })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: /六、操作建议与仓位管理/ })).toBeVisible();
  const positionCard = page.locator(".n-card").filter({
    has: page.getByRole("heading", { name: /六、操作建议与仓位管理/ }),
  });
  await expect(positionCard.locator(".premium-donut-chart")).toHaveCount(0);
  const positionTierChart = positionCard.locator(".position-tier-chart");
  await expect(positionTierChart).toHaveAttribute("data-tier-count", "3");
  await expect(positionTierChart).toHaveAttribute("aria-label", /¥232\.74/);
  await expect(positionTierChart).toHaveAttribute("aria-label", /40%/);
  await positionTierChart.scrollIntoViewIfNeeded();
  const positionTierCanvasBox = await positionTierChart.locator("canvas").boundingBox();
  expect(positionTierCanvasBox).not.toBeNull();
  expect(positionTierCanvasBox!.height).toBeCloseTo(48, 0);
  if (page.viewportSize()!.width > 720) {
    await page.mouse.move(
      positionTierCanvasBox!.x + positionTierCanvasBox!.width * 0.85,
      positionTierCanvasBox!.y + positionTierCanvasBox!.height / 2,
    );
    await expect(page.getByText("触发价 ¥190")).toBeVisible();
  }
  const positionTableBox = await positionCard.locator(".table-shell").first().boundingBox();
  const positionCardBox = await positionCard.boundingBox();
  expect(positionTableBox).not.toBeNull();
  expect(positionCardBox).not.toBeNull();
  expect(positionTableBox!.width / positionCardBox!.width).toBeGreaterThan(0.84);
  const lastTableCellBorderBottom = await positionCard
    .locator(".table-shell")
    .first()
    .locator("tbody tr")
    .last()
    .locator("td")
    .last()
    .evaluate((element) => getComputedStyle(element).borderBottomWidth);
  expect(lastTableCellBorderBottom).toBe("0px");
  const returnStack = page.locator(".detail-panel .return-stack-chart").first();
  const returnStackCanvasBox = await returnStack.locator("canvas").boundingBox();
  expect(returnStackCanvasBox).not.toBeNull();
  expect(returnStackCanvasBox!.height).toBeCloseTo(48, 0);
  await expect(returnStack).toContainText("收益拆解");
  await expect(returnStack).toHaveAttribute("data-segment-count", "3");
  await expect(page.getByRole("heading", { name: /七、预期收益率/ })).toBeVisible();
  expect(await page.locator(".detail-panel canvas").count()).toBeGreaterThanOrEqual(6);

  await page.locator(".app-scrollbar .n-scrollbar-container").evaluate((element) => {
    element.scrollTo({ top: element.scrollHeight });
  });
  const backButton = page.getByRole("button", { name: "返回排名" });
  await expect(backButton).toBeVisible();
  const backBarBox = await backBar.boundingBox();
  expect(backBarBox).not.toBeNull();
  expect(backBarBox!.y).toBeCloseTo(64, 0);
  expect(backBarBox!.height).toBeCloseTo(initialBackBarBox!.height, 0);
  await backButton.click();
  await expect(page).toHaveURL(/\/(?:\?|$)/);
  await expect(page.getByRole("heading", { name: "性价比 Top3" })).toBeVisible();
});

test("renders unavailable gauges with an explicit missing value", async ({ page }) => {
  await page.goto("/valuations/34?profile=balanced");

  await expect(
    page.getByRole("img", { name: "估值历史分位 未获取" }),
  ).toBeVisible();
  await expect(
    page.getByRole("img", { name: "税后股息率 未获取" }),
  ).toBeVisible();
  await expect(page.getByRole("img", { name: /安全边际/ }).first()).toBeVisible();
});

test("keeps Ask AI open while the page scrolls and supports drag and resize", async ({
  page,
}) => {
  await page.goto("/valuations/14?profile=balanced");
  const trigger = page.getByRole("button", { name: "展开问 AI" });
  await expect(trigger).toBeVisible();
  await trigger.click();
  const panel = page.getByRole("dialog", { name: "问 AI" });
  await expect(panel).toBeVisible();
  await page.waitForTimeout(480);
  const initial = await panel.boundingBox();
  expect(initial).not.toBeNull();
  const initialStyle = await panel.evaluate((element) => ({
    width: getComputedStyle(element).width,
    height: getComputedStyle(element).height,
  }));

  await page.locator(".app-scrollbar .n-scrollbar-container").evaluate((element) => {
    element.scrollTop = 640;
    element.dispatchEvent(new Event("scroll"));
  });
  await expect(panel).toBeVisible();
  const afterPageScroll = await panel.boundingBox();
  expect(afterPageScroll).not.toBeNull();
  const afterScrollStyle = await panel.evaluate((element) => ({
    width: getComputedStyle(element).width,
    height: getComputedStyle(element).height,
  }));
  expect(afterScrollStyle).toEqual(initialStyle);

  const headerBox = await panel.locator(".ask-float-header").boundingBox();
  expect(headerBox).not.toBeNull();
  await page.mouse.move(headerBox!.x + 80, headerBox!.y + 18);
  await page.mouse.down();
  await page.mouse.move(headerBox!.x - 120, headerBox!.y + 18, { steps: 6 });
  await page.mouse.up();
  const afterDrag = await panel.boundingBox();
  expect(afterDrag).not.toBeNull();
  expect(afterDrag!.x).toBeLessThan(initial!.x - 100);
  expect(afterDrag!.x).toBeGreaterThanOrEqual(24);
  expect(afterDrag!.x + afterDrag!.width).toBeLessThanOrEqual(
    (page.viewportSize()?.width ?? 1280) - 24,
  );

  const westEdge = panel.locator(".ask-float-resize-edge--w");
  const northEdge = panel.locator(".ask-float-resize-edge--n");
  const northWestCorner = panel.locator(".ask-float-resize-edge--nw");
  await expect(westEdge).toHaveCSS("cursor", "ew-resize");
  await expect(northEdge).toHaveCSS("cursor", "ns-resize");
  await expect(northWestCorner).toHaveCSS("cursor", "nwse-resize");

  const westEdgeBox = await westEdge.boundingBox();
  expect(westEdgeBox).not.toBeNull();
  await page.mouse.move(westEdgeBox!.x + 4, westEdgeBox!.y + 40);
  await page.mouse.down();
  await page.mouse.move(westEdgeBox!.x + 56, westEdgeBox!.y + 40, { steps: 6 });
  await page.mouse.up();
  const afterWidthResize = await panel.boundingBox();
  expect(afterWidthResize).not.toBeNull();
  expect(afterWidthResize!.x).toBeGreaterThan(afterDrag!.x + 40);
  expect(afterWidthResize!.width).toBeLessThan(afterDrag!.width - 40);

  const northEdgeBox = await northEdge.boundingBox();
  expect(northEdgeBox).not.toBeNull();
  await page.mouse.move(northEdgeBox!.x + 80, northEdgeBox!.y + 4);
  await page.mouse.down();
  await page.mouse.move(northEdgeBox!.x + 80, northEdgeBox!.y + 36, { steps: 6 });
  await page.mouse.up();
  const afterHeightResize = await panel.boundingBox();
  expect(afterHeightResize).not.toBeNull();
  expect(afterHeightResize!.y).toBeGreaterThan(afterWidthResize!.y + 20);
  expect(afterHeightResize!.height).toBeLessThan(afterWidthResize!.height - 20);

  await panel.getByRole("button", { name: "收起问 AI" }).click();
  const collapseState = await panel.evaluate((element) => ({
    transform: element.style.getPropertyValue("--ask-collapse-transform"),
    transition: getComputedStyle(element).transitionDuration,
  }));
  const collapseTransform = collapseState.transform;
  expect(collapseTransform).toContain("scale(");
  expect(collapseState.transition).toContain("0.34s");
  await expect(trigger).toBeVisible();
  await expect(panel).toHaveCount(0);
  await expect(trigger).toBeVisible();

  await trigger.click();
  await expect(panel).toBeVisible();
  await page.waitForTimeout(480);
  const restored = await panel.boundingBox();
  expect(restored).not.toBeNull();
  expect(restored!.x).toBeCloseTo(afterHeightResize!.x, 0);
  expect(restored!.y).toBeCloseTo(afterHeightResize!.y, 0);
  expect(restored!.width).toBeCloseTo(afterHeightResize!.width, 0);
  expect(restored!.height).toBeCloseTo(afterHeightResize!.height, 0);
});

test("drags the Ask AI bubble and returns the panel to its nearest corner", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/valuations/14?profile=balanced");

  const trigger = page.getByRole("button", { name: "展开问 AI" });
  await expect(trigger).toBeVisible();
  const triggerBox = await trigger.boundingBox();
  expect(triggerBox).not.toBeNull();

  await page.mouse.move(triggerBox!.x + 27, triggerBox!.y + 27);
  await page.mouse.down();
  await page.mouse.move(127, 127, { steps: 8 });
  await page.mouse.up();
  await expect(page.getByRole("dialog", { name: "问 AI" })).toHaveCount(0);

  const draggedTrigger = await trigger.boundingBox();
  expect(draggedTrigger).not.toBeNull();
  expect(draggedTrigger!.x).toBeCloseTo(100, 0);
  expect(draggedTrigger!.y).toBeCloseTo(100, 0);

  await trigger.click();
  const panel = page.getByRole("dialog", { name: "问 AI" });
  await expect(panel).toBeVisible();
  await page.waitForTimeout(480);
  const openedFromTopLeft = await panel.boundingBox();
  expect(openedFromTopLeft).not.toBeNull();
  expect(openedFromTopLeft!.x).toBeCloseTo(draggedTrigger!.x, 0);
  expect(openedFromTopLeft!.y).toBeCloseTo(draggedTrigger!.y, 0);
  expect(openedFromTopLeft!.x + openedFromTopLeft!.width).toBeLessThanOrEqual(1416);
  expect(openedFromTopLeft!.y + openedFromTopLeft!.height).toBeLessThanOrEqual(876);

  const header = await panel.locator(".ask-float-header").boundingBox();
  expect(header).not.toBeNull();
  await page.mouse.move(header!.x + 80, header!.y + 18);
  await page.mouse.down();
  await page.mouse.move(header!.x + 696, header!.y + 98, { steps: 10 });
  await page.mouse.up();
  const draggedPanel = await panel.boundingBox();
  expect(draggedPanel).not.toBeNull();

  await panel.getByRole("button", { name: "收起问 AI" }).click();
  const collapseTransform = await page
    .locator(".ask-float-panel")
    .evaluate((element) =>
      element.style.getPropertyValue("--ask-collapse-transform"),
    );
  const collapseGeometry = collapseTransform.match(
    /^translate\((-?[\d.]+)px, (-?[\d.]+)px\) scale\(([\d.]+), ([\d.]+)\)$/,
  );
  expect(collapseGeometry).not.toBeNull();
  await expect(panel).toHaveCount(0);
  await expect(trigger).toBeVisible();
  const cornerTrigger = await trigger.boundingBox();
  expect(cornerTrigger).not.toBeNull();
  expect(cornerTrigger!.x).toBeCloseTo(
    draggedPanel!.x + draggedPanel!.width - 54,
    0,
  );
  expect(cornerTrigger!.y).toBeCloseTo(
    draggedPanel!.y + draggedPanel!.height - 54,
    0,
  );
  expect(Number(collapseGeometry![1])).toBeCloseTo(
    cornerTrigger!.x - draggedPanel!.x,
    2,
  );
  expect(Number(collapseGeometry![2])).toBeCloseTo(
    cornerTrigger!.y - draggedPanel!.y,
    2,
  );
  expect(Number(collapseGeometry![3])).toBeCloseTo(
    54 / draggedPanel!.width,
    4,
  );
  expect(Number(collapseGeometry![4])).toBeCloseTo(
    54 / draggedPanel!.height,
    4,
  );

  await trigger.click();
  await expect(panel).toBeVisible();
  await page.waitForTimeout(480);
  const reopened = await panel.boundingBox();
  expect(reopened).not.toBeNull();
  expect(reopened!.x).toBeCloseTo(draggedPanel!.x, 0);
  expect(reopened!.y).toBeCloseTo(draggedPanel!.y, 0);
  expect(reopened!.width).toBeCloseTo(draggedPanel!.width, 0);
  expect(reopened!.height).toBeCloseTo(draggedPanel!.height, 0);
});

test("keeps the ranking usable on a narrow screen", async ({ page }) => {
  await page.goto("/?profile=balanced");

  await expect(
    page.getByRole("button", { name: "均衡", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator(".status-card")).toHaveCount(0);
  await expect(page.locator(".top-card").first()).toBeVisible();
  await expect(page.locator(".etf-table")).toBeVisible();
  await expect(page.locator(".excluded-table")).toBeVisible();
  await expect(page.getByText("只看估值偏旧")).toHaveCount(0);

  await page.locator(".top-card").first().click();
  await expect(page.locator(".detail-panel")).toBeVisible();
  await expect(page.getByRole("heading", { name: /六、操作建议与仓位管理/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: /八、风险提示/ })).toBeVisible();
  await expect(page.getByText(/lv-[hml]/)).toHaveCount(0);
  await expect(
    page.getByText(/风险等级：高 \/ 中 \/ 低。共同风险在前，市场间风险在后/),
  ).toBeVisible();
  await expect(page.getByText(/／ H 股/)).toHaveCount(0);
  await expect(page.getByText(/；H 股约/)).toBeVisible();
  await expect(page).toHaveURL(/profile=balanced/);
});

test("risk profile controls do not overlap the top three container", async ({ page }) => {
  await page.setViewportSize({ width: 960, height: 720 });
  await page.goto("/?profile=conservative");
  await page.waitForSelector(".top3-card");

  const profileBox = await page.locator(".profile-switcher").boundingBox();
  const topThreeBox = await page.locator(".top3-card").boundingBox();
  expect(profileBox).not.toBeNull();
  expect(topThreeBox).not.toBeNull();
  expect(profileBox!.y + profileBox!.height).toBeLessThan(topThreeBox!.y);
});

test("dashboard and update cards keep consistent spacing and heights", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/");

  const analysisCard = page.locator(".analysis-card");
  const staleTag = await page.locator(".dashboard-stale-tag").boundingBox();
  const titleBox = await page.locator(".dashboard-title").boundingBox();
  const titleRowBox = await page.locator(".dashboard-title-row").boundingBox();
  const metaBox = await page.locator(".dashboard-meta").boundingBox();
  const heroBox = await page.locator(".dashboard-hero").boundingBox();
  const toolbarBox = await page.locator(".toolbar").boundingBox();
  const topThreeBox = await page.locator(".top3-card").boundingBox();
  expect(staleTag).not.toBeNull();
  expect(titleBox).not.toBeNull();
  expect(titleRowBox).not.toBeNull();
  expect(metaBox).not.toBeNull();
  expect(heroBox).not.toBeNull();
  expect(toolbarBox).not.toBeNull();
  expect(topThreeBox).not.toBeNull();
  expect(staleTag!.x).toBeGreaterThanOrEqual(titleBox!.x + titleBox!.width);
  expect(
    Math.abs(
      staleTag!.y + staleTag!.height / 2
        - (titleBox!.y + titleBox!.height / 2),
    ),
  ).toBeLessThanOrEqual(1);
  expect(metaBox!.y - (titleRowBox!.y + titleRowBox!.height)).toBeCloseTo(10, 0);
  expect(topThreeBox!.y - (toolbarBox!.y + toolbarBox!.height)).toBeCloseTo(20, 0);
  expect(topThreeBox!.y - (heroBox!.y + heroBox!.height)).toBeCloseTo(12, 0);
  const profileSwitcherBox = await page.locator(".profile-switcher").boundingBox();
  const addButtonBox = await page.getByRole("button", { name: "添加标的" }).boundingBox();
  const filterButtonBox = await page.getByRole("button", { name: "筛选" }).boundingBox();
  expect(profileSwitcherBox).not.toBeNull();
  expect(addButtonBox).not.toBeNull();
  expect(filterButtonBox).not.toBeNull();
  expect(profileSwitcherBox!.height).toBeCloseTo(filterButtonBox!.height, 0);
  expect(addButtonBox!.x - (profileSwitcherBox!.x + profileSwitcherBox!.width)).toBeCloseTo(8, 0);
  expect(profileSwitcherBox!.x).toBeGreaterThan(heroBox!.x + heroBox!.width / 2);
  expect(filterButtonBox!.x + filterButtonBox!.width).toBeCloseTo(
    heroBox!.x + heroBox!.width,
    0,
  );
  await expect(analysisCard).toBeVisible();
  await expect(analysisCard.locator(".n-select")).toHaveCount(0);
  await expect(analysisCard.locator(".scatter-chart")).toBeVisible();
  const chartBox = await analysisCard.locator(".scatter-chart").boundingBox();
  expect(chartBox).not.toBeNull();
  expect(chartBox!.height).toBeGreaterThanOrEqual(540);
  expect(chartBox!.width).toBeGreaterThan(chartBox!.height);
  await expect(page.locator(".filter-card")).toHaveCount(0);
  await expect(page.locator(".filter-popover")).toHaveCount(0);
  const layoutBeforeFilters = await page.locator(".top3-card").boundingBox();
  await page.getByRole("button", { name: "筛选" }).click();
  await expect(page.locator(".filter-popover")).toBeVisible();
  await expect(page.locator(".filter-popover .n-select")).toHaveCount(3);
  await expect(page.locator(".filter-popover .n-select").first()).toBeVisible();
  await page.locator(".filter-popover .n-select").first().click();
  await expect(page.getByText("中国市场", { exact: true })).toHaveCount(0);
  await expect(page.getByText("中国 ETF", { exact: true })).toHaveCount(0);
  const layoutAfterFilters = await page.locator(".top3-card").boundingBox();
  expect(layoutBeforeFilters).not.toBeNull();
  expect(layoutAfterFilters).not.toBeNull();
  expect(Math.abs(layoutBeforeFilters!.y - layoutAfterFilters!.y)).toBeLessThan(1);
  const tableShellStyle = await page.locator(".table-shell").first().evaluate((element) => {
    const style = getComputedStyle(element);
    return {
      borderStyle: style.borderStyle,
      borderWidth: Number.parseFloat(style.borderWidth),
      paddingLeft: Number.parseFloat(style.paddingLeft),
    };
  });
  expect(tableShellStyle.borderStyle).toBe("solid");
  expect(tableShellStyle.borderWidth).toBeGreaterThanOrEqual(1);
  expect(tableShellStyle.paddingLeft).toBeGreaterThanOrEqual(10);
  const tableBottomBorder = await page.locator(".ranking-table").first().evaluate(
    (element) => getComputedStyle(element).borderBottomWidth,
  );
  expect(tableBottomBorder).toBe("0px");
  const rankingHeading = page.locator(".ranking-card").first().locator(".card-heading");
  const headingBox = await rankingHeading.locator(".n-h").boundingBox();
  const badgeBox = await rankingHeading.locator(".n-tag").boundingBox();
  expect(headingBox).not.toBeNull();
  expect(badgeBox).not.toBeNull();
  const headingCenter = headingBox!.y + headingBox!.height / 2;
  const badgeCenter = badgeBox!.y + badgeBox!.height / 2;
  expect(Math.abs(headingCenter - badgeCenter)).toBeLessThanOrEqual(1);

  await page.goto("/updates");
  const statusCards = page.locator(".ops-status-grid .n-card");
  await expect(statusCards).toHaveCount(4);
  const first = await statusCards.nth(0).boundingBox();
  const second = await statusCards.nth(1).boundingBox();
  const hero = await page.locator(".updates-title").boundingBox();
  const statusGrid = await page.locator(".ops-status-grid").boundingBox();
  expect(first).not.toBeNull();
  expect(second).not.toBeNull();
  expect(hero).not.toBeNull();
  expect(statusGrid).not.toBeNull();
  const horizontalGap = second!.x - (first!.x + first!.width);
  const verticalGap = statusGrid!.y - (hero!.y + hero!.height);
  const configuredGap = await page.locator(".ops-status-grid").evaluate(
    (element) => Number.parseFloat(getComputedStyle(element).gap),
  );
  expect(configuredGap).toBe(20);
  expect(horizontalGap).toBeCloseTo(configuredGap, 0);
  expect(verticalGap).toBeCloseTo(configuredGap, 0);
  expect(Math.abs(horizontalGap - verticalGap)).toBeLessThanOrEqual(2);
});

test("naive scrollbar keeps page width stable between routes", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await page.waitForSelector(".app-scrollbar");

  const homeHeader = await page.locator(".n-layout-header").boundingBox();
  const bodyOverflow = await page.locator("body").evaluate(
    (element) => getComputedStyle(element).overflow,
  );
  expect(homeHeader).not.toBeNull();
  expect(bodyOverflow).toBe("hidden");

  await page.goto("/updates");
  await page.waitForSelector(".app-scrollbar");
  const updatesHeader = await page.locator(".n-layout-header").boundingBox();
  expect(updatesHeader).not.toBeNull();
  expect(Math.abs(homeHeader!.x - updatesHeader!.x)).toBeLessThan(1);
  expect(Math.abs(homeHeader!.width - updatesHeader!.width)).toBeLessThan(1);
});

test("filtered top three keeps gold silver bronze positions", async ({ page }) => {
  await page.goto("/");
  const filterTrigger = page
    .locator(".toolbar")
    .getByRole("button", { name: /筛选/ });
  const selectMarket = async (label: "A 股" | "H 股") => {
    await filterTrigger.click();
    await page.locator(".filter-popover .n-select").first().click();
    await page.getByText(label, { exact: true }).click();
    await page.keyboard.press("Escape");
    await filterTrigger.click();
    await expect(page.locator(".filter-popover")).toBeHidden();
    await expect(page.locator(".n-spin")).toHaveCount(0);
  };

  await selectMarket("H 股");
  await expect(page.locator(".top-card")).toHaveCount(3);
  await expect(page.locator(".top-card")).toContainText([".HK", ".HK", ".HK"]);
  expect(
    await page.locator(".top-card").evaluateAll((cards) =>
      cards.every((card) => !card.textContent?.includes(".SH")),
    ),
  ).toBe(true);

  await selectMarket("A 股");
  await expect(page.locator(".top-card")).toContainText([".SH", ".SH", ".SH"]);
  expect(
    await page.locator(".top-card").evaluateAll((cards) =>
      cards.every((card) => !card.textContent?.includes(".HK")),
    ),
  ).toBe(true);

  await selectMarket("H 股");
  await expect(page.locator(".top-card")).toHaveCount(3);
  await expect(page.locator(".top-card")).toContainText([".HK", ".HK", ".HK"]);
  await expect(page.locator(".top-card.rank-1 .top-rank")).toHaveText("01");
  await expect(page.locator(".top-card.rank-2 .top-rank")).toHaveText("02");
});
