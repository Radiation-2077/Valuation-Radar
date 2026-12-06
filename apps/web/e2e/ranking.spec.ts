import { expect, test } from "./support/test";

test("switches risk profile and opens a valuation detail", async ({ page }) => {
  await page.goto("/");

  await expect(page.getByRole("heading", { name: "风险调整后的性价比" })).toBeVisible();
  await expect(page.getByText("DECISION SYSTEM / LIVE RANK")).toHaveCount(0);
  await expect(page.getByText("把估值结论，压缩成可执行的排序。")).toHaveCount(0);
  await expect(page.locator(".dashboard-stale-tag")).toBeVisible();
  await expect(page.getByText("排名计算")).toHaveCount(0);
  await expect(page.getByText("最新估值")).toHaveCount(0);
  await expect(page.getByText("最新行情")).toHaveCount(0);
  await expect(page.getByText("排序单元")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "性价比Top3" })).toBeVisible();
  await expect(page.locator(".top-card")).toHaveCount(3);
  await expect(page.locator(".top-card.rank-1")).toHaveCount(1);
  await expect(page.locator(".top-card.rank-2")).toHaveCount(1);
  await expect(page.locator(".top-card.rank-3")).toHaveCount(1);
  const topCardBoxes = await page.locator(".top-card").evaluateAll((cards) =>
    cards.map((card) => card.getBoundingClientRect().height),
  );
  expect(Math.max(...topCardBoxes) - Math.min(...topCardBoxes)).toBeLessThan(1);
  await expect(page.locator(".top-thesis").first()).toHaveCSS("-webkit-line-clamp", "4");
  await expect(page.getByRole("table").first()).toBeVisible();

  const aggressiveButton = page.getByRole("button", { name: "进取", exact: true });
  await expect(page.locator(".profile-switcher").getByRole("button")).toHaveCount(3);
  await aggressiveButton.click();
  await page.waitForSelector(".profile-slide-left-enter-active");
  await expect(page.locator(".n-spin")).toHaveCount(0);
  await expect(page).toHaveURL(/profile=aggressive/);
  await expect(aggressiveButton).toHaveAttribute("aria-pressed", "true");
  await expect(
    page.locator(".top3-card .n-tag").filter({ hasText: "以预期收益为主" }),
  ).toBeVisible();
  await expect(
    page.locator(".top3-card .n-tag").filter({ hasText: "收益 40%" }),
  ).toBeVisible();

  const firstCard = page.locator(".top-card").first();
  await expect(firstCard).toContainText("宁德时代");
  await firstCard.click();

  await expect(page).toHaveURL(/profile=aggressive/);
  await expect(page).toHaveURL(/\/valuations\/\d+/);
  await expect(page.locator(".detail-panel")).toBeVisible();
  await expect(page.locator(".detail-panel h1")).toContainText("宁德时代");
  await expect(page.locator(".detail-panel h1")).toHaveCSS("font-size", "36px");
  await expect(page.locator(".detail-panel .detail-title")).toHaveCSS("margin-top", "8px");
  await expect(page.locator(".detail-panel .detail-thesis")).toHaveCSS(
    "-webkit-line-clamp",
    "3",
  );
  await expect(page.locator(".detail-panel .detail-thesis")).toHaveCSS("max-width", "640px");
  await expect(page.locator(".detail-panel .detail-thesis")).toHaveCSS("margin-top", "8px");
  await expect(page.locator(".detail-panel .detail-thesis")).toHaveCSS("line-height", "28px");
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
  const decisionDashboardBox = await decisionDashboard.boundingBox();
  const qualityCardBox = await qualityCard.boundingBox();
  expect(decisionDashboardBox).not.toBeNull();
  expect(qualityCardBox).not.toBeNull();
  expect(qualityCardBox!.y - (decisionDashboardBox!.y + decisionDashboardBox!.height)).toBeCloseTo(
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

test("keeps Ask Codex floating and collapses it when the page scrolls", async ({
  page,
}) => {
  await page.goto("/valuations/14?profile=balanced");
  const trigger = page.getByRole("button", { name: "展开问 Codex" });
  await expect(trigger).toBeVisible();
  await trigger.click();
  await expect(page.getByRole("dialog", { name: "问 Codex" })).toBeVisible();
  await page.locator(".n-scrollbar-container").first().evaluate((element) => {
    element.scrollTop = 640;
    element.dispatchEvent(new Event("scroll"));
  });
  await expect(page.getByRole("dialog", { name: "问 Codex" })).toHaveCount(0);
  await expect(trigger).toBeVisible();
});

test("merges a legacy scenario section into the valuation range", async ({ page }) => {
  await page.goto("/valuations/1?profile=balanced");

  await expect(page.getByText("估值情景对比", { exact: false })).toHaveCount(0);
  const range = page.locator(".range-position-chart").first();
  await expect(range).toHaveAttribute(
    "data-scenarios",
    "保守 ¥4.5|中性 ¥5.3|乐观 ¥6.3",
  );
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
  const toolbarBox = await page.locator(".toolbar").boundingBox();
  const topThreeBox = await page.locator(".top3-card").boundingBox();
  expect(staleTag).not.toBeNull();
  expect(titleBox).not.toBeNull();
  expect(toolbarBox).not.toBeNull();
  expect(topThreeBox).not.toBeNull();
  expect(titleBox!.y - (staleTag!.y + staleTag!.height)).toBeCloseTo(8, 0);
  expect(toolbarBox!.y - (titleBox!.y + titleBox!.height)).toBeCloseTo(4, 0);
  expect(topThreeBox!.y - (toolbarBox!.y + toolbarBox!.height)).toBeCloseTo(12, 0);
  const profileSwitcherBox = await page.locator(".profile-switcher").boundingBox();
  const filterButtonBox = await page.getByRole("button", { name: "筛选" }).boundingBox();
  expect(profileSwitcherBox).not.toBeNull();
  expect(filterButtonBox).not.toBeNull();
  expect(profileSwitcherBox!.height).toBeCloseTo(filterButtonBox!.height, 0);
  expect(profileSwitcherBox!.x).toBeCloseTo(toolbarBox!.x, 0);
  expect(filterButtonBox!.x + filterButtonBox!.width).toBeCloseTo(
    toolbarBox!.x + toolbarBox!.width,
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
