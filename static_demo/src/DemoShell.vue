<script setup lang="ts">
import App from "@/App.vue";

import { resetStaticDemo } from "./store";
</script>

<template>
  <div class="static_demo-root">
    <App />
    <aside class="static_demo-dock" aria-label="静态演示说明">
      <div class="static_demo-copy">
        <strong>STATIC DEMO</strong>
        <span>冻结示例数据，不连接真实行情或 DeepSeek</span>
        <small>在“添加标的”中输入“美的集团”可体验新增，所有操作仅保存在本机浏览器。</small>
      </div>
      <button type="button" @click="resetStaticDemo">重置演示</button>
    </aside>
  </div>
</template>

<style scoped>
.static_demo-root {
  min-height: 100vh;
}

.static_demo-dock {
  position: fixed;
  z-index: 4000;
  left: 16px;
  bottom: 16px;
  display: flex;
  gap: 14px;
  align-items: center;
  max-width: min(520px, calc(100vw - 32px));
  padding: 10px 12px 10px 14px;
  color: #d8ecff;
  background:
    linear-gradient(135deg, rgb(10 39 66 / 96%), rgb(11 29 48 / 96%));
  border: 1px solid rgb(104 207 255 / 42%);
  border-radius: 12px;
  box-shadow: 0 12px 34px rgb(0 0 0 / 42%);
  backdrop-filter: blur(12px);
}

.static_demo-copy {
  display: grid;
  gap: 2px;
  min-width: 0;
  line-height: 1.35;
}

.static_demo-copy strong {
  color: #75e7ff;
  font-size: 10px;
  letter-spacing: 0.16em;
}

.static_demo-copy span {
  font-size: 12px;
  font-weight: 600;
}

.static_demo-copy small {
  color: rgb(216 236 255 / 68%);
  font-size: 11px;
}

.static_demo-dock button {
  flex: 0 0 auto;
  padding: 6px 10px;
  color: #06131e;
  font: inherit;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
  background: #72e3c2;
  border: 0;
  border-radius: 8px;
}

.static_demo-dock button:hover {
  background: #9cf4da;
}

@media (max-width: 640px) {
  .static_demo-dock {
    right: 10px;
    bottom: 10px;
    left: 10px;
    max-width: none;
  }

  .static_demo-copy small {
    display: none;
  }
}
</style>
