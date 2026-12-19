import { expect, test } from "./support/test";

test("archives, restores and permanently deletes an instrument", async ({ page }) => {
  let archived = false;
  let deleted = false;
  let purgeConfirmation = "";

  const instrument = () => ({
    id: 901,
    name: "测试银行",
    asset_type: "stock",
    path: "financial",
    industry: "银行",
    verdict: "观察",
    enabled: !archived,
    archived_at: archived ? "2026-10-25T00:00:00" : null,
    archive_reason: archived ? "手动移出标的库" : "",
    markets: ["A", "H"],
    listings: [
      { market: "A", code: "600036.SH", currency: "CNY", enabled: !archived },
      { market: "H", code: "03968.HK", currency: "HKD", enabled: !archived },
    ],
    report_count: 2,
    latest_analysis_date: "2026-10-24",
  });

  await page.route("**/api/v1/instruments", (route) =>
    route.fulfill({
      json: { items: deleted ? [] : [instrument()] },
    }),
  );
  await page.route("**/api/v1/instruments/901/restore", (route) => {
    archived = false;
    return route.fulfill({
      json: {
        instrument_id: 901,
        name: "测试银行",
        status: "active",
        archived_at: null,
        archive_reason: "",
      },
    });
  });
  await page.route("**/api/v1/instruments/901/purge?*", (route) => {
    purgeConfirmation = new URL(route.request().url()).searchParams.get("confirmation") ?? "";
    deleted = true;
    return route.fulfill({
      json: {
        instrument_id: 901,
        name: "测试银行",
        deleted_listings: 2,
        deleted_reports: 2,
        deleted_jobs: 1,
      },
    });
  });
  await page.route("**/api/v1/instruments/901", (route) => {
    archived = true;
    return route.fulfill({
      json: {
        instrument_id: 901,
        name: "测试银行",
        status: "archived",
        archived_at: "2026-10-25T00:00:00",
        archive_reason: "手动移出标的库",
      },
    });
  });

  await page.goto("/");
  await page.getByRole("button", { name: "标的库" }).click();

  const row = page.locator(".instrument-library-row");
  await expect(row).toContainText("测试银行");
  await expect(row).toContainText("600036.SH");
  await expect(row).toContainText("03968.HK");

  await page.getByRole("button", { name: "删除 测试银行" }).click();
  await page.getByRole("button", { name: "移出榜单" }).click();
  await expect(row).toContainText("已归档");
  await expect(page.getByRole("button", { name: "恢复 测试银行" })).toBeVisible();

  await page.getByRole("button", { name: "恢复 测试银行" }).click();
  await expect(row).toContainText("当前");

  await page.getByRole("button", { name: "删除 测试银行" }).click();
  await page.getByRole("button", { name: "移出榜单" }).click();
  await page.getByRole("button", { name: "彻底删除 测试银行" }).click();

  const confirmation = page.getByPlaceholder("测试银行");
  await confirmation.fill("测试银行");
  await page.getByRole("button", { name: "永久删除" }).click();

  expect(purgeConfirmation).toBe("测试银行");
  await expect(page.getByText("标的库还是空的")).toBeVisible();
});

test("searches instruments by name, listing code and multi-term metadata", async ({
  page,
}) => {
  const items = [
    {
      id: 911,
      name: "宁德时代",
      asset_type: "stock",
      path: "stable",
      industry: "储能设备",
      verdict: "买入",
      enabled: true,
      archived_at: null,
      archive_reason: "",
      markets: ["A", "H"],
      listings: [
        { market: "A", code: "300750.SZ", currency: "CNY", enabled: true },
        { market: "H", code: "03750.HK", currency: "HKD", enabled: true },
      ],
      report_count: 2,
      latest_analysis_date: "2026-12-19",
    },
    {
      id: 912,
      name: "招商银行",
      asset_type: "stock",
      path: "financial",
      industry: "银行",
      verdict: "观察",
      enabled: true,
      archived_at: null,
      archive_reason: "",
      markets: ["A", "H"],
      listings: [
        { market: "A", code: "600036.SH", currency: "CNY", enabled: true },
        { market: "H", code: "03968.HK", currency: "HKD", enabled: true },
      ],
      report_count: 1,
      latest_analysis_date: "2026-12-18",
    },
  ];

  await page.route("**/api/v1/instruments", (route) =>
    route.fulfill({ json: { items } }),
  );

  await page.goto("/");
  await page.getByRole("button", { name: "标的库" }).click();

  const search = page.getByPlaceholder("搜索名称、代码、市场、行业或路径");
  const rows = page.locator(".instrument-library-row");
  await expect(rows).toHaveCount(2);

  await search.fill("宁德");
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText("宁德时代");
  await expect(page.getByText("当前 1", { exact: true })).toBeVisible();

  await search.fill("03968");
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText("招商银行");

  await search.fill("银行 H");
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText("招商银行");

  await search.fill("不存在的标的");
  await expect(rows).toHaveCount(0);
  await expect(page.getByText("没有找到匹配的标的")).toBeVisible();
});
