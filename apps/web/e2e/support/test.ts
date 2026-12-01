import {
  expect,
  test as base,
} from "@playwright/test";

import { installDefaultApiRoutes } from "./apiFixtures";

export const test = base.extend({
  page: async ({ page }, use) => {
    installDefaultApiRoutes(page);
    await use(page);
  },
});

export { expect };
