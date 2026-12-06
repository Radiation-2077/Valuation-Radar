import { expect, test } from "./support/test";

test("keeps the browser title in sync with routes and valuation detail", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveTitle("性价比排名 · 估值雷达");

  await page.goto("/updates");
  await expect(page).toHaveTitle("更新中心 · 估值雷达");

  await page.goto("/");
  await page.locator(".top-card").first().click();
  await expect(page).toHaveTitle(/^.+\s[AH]\s·\s估值雷达$/);
  await page.getByRole("button", { name: "返回排名" }).click();
  await expect(page).toHaveTitle("性价比排名 · 估值雷达");

  await page.goto("/valuations/invalid");
  await expect(page).toHaveTitle("估值详情 · 估值雷达");
});
