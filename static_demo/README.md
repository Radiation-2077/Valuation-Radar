# 估值雷达静态演示

这里是估值雷达的纯前端演示站，用于 GitHub Pages 或任意静态文件服务器。

它复用 `apps/web` 的正式页面和组件，但：

- 不启动 Python、FastAPI、worker 或 scheduler；
- 不连接行情、财务数据源或 DeepSeek；
- 不依赖任何外部 CDN；
- 所有数据都来自 `public/data/` 中冻结的示例快照；
- 用户操作、任务进度、标的库和问 AI 仅保存在浏览器本地，可通过页面上的“重置演示”恢复。

## 本地开发

在仓库根目录执行：

```bash
pnpm install
pnpm static_demo:dev
```

打开 <http://127.0.0.1:5174>。

## 构建

```bash
pnpm static_demo:build
```

产物输出到 `static_demo/dist/`，使用相对资源路径和 Hash 路由，可以部署到 GitHub Pages 的仓库子路径。

## 部署到 GitHub Pages

仓库已经包含 `.github/workflows/static_demo.yml`。首次使用时：

1. 在 GitHub 仓库进入 **Settings → Pages**；
2. 将 **Build and deployment → Source** 设置为 **GitHub Actions**；
3. 推送到 `main` 分支，或手动运行 **Deploy static demo to GitHub Pages** 工作流；
4. 部署完成后访问 `https://<用户名>.github.io/<仓库名>/`。

页面使用 Hash 路由，例如 `#/valuations/212?profile=balanced`，刷新子页面时不需要服务器配置 404 回退。

## 刷新演示数据

先启动本地正式 API，再在仓库根目录执行：

```bash
node scripts/python.mjs static_demo/scripts/export_data.py
pnpm static_demo:build
```

导出脚本只读取公开报告、估值、运行记录和标的列表，不读取 DeepSeek Token、问 AI 对话或私有配置，并会清理本机绝对路径。
