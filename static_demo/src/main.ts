import { VueQueryPlugin } from "@tanstack/vue-query";
import { createApp } from "vue";
import "katex/dist/katex.min.css";

import "@/styles/index.css";

import DemoShell from "./DemoShell.vue";
import { createDemoRouter } from "./router";
import { initializeDemoData } from "./store";

window.__VALUATION_RADAR_DEMO__ = true;

const root = document.querySelector<HTMLDivElement>("#app");
if (!root) {
  throw new Error("Missing #app root");
}

initializeDemoData()
  .then(() => {
    createApp(DemoShell)
      .use(createDemoRouter())
      .use(VueQueryPlugin)
      .mount(root);
  })
  .catch((error: unknown) => {
    root.innerHTML = "";
    const panel = document.createElement("div");
    panel.style.cssText =
      "max-width:560px;margin:12vh auto;padding:24px;color:#d8ecff;font-family:system-ui;background:#10253a;border:1px solid #375875;border-radius:12px";
    const title = document.createElement("strong");
    title.textContent = "静态演示数据加载失败";
    const message = document.createElement("p");
    message.textContent =
      error instanceof Error ? error.message : String(error);
    panel.append(title, message);
    root.append(panel);
  });
