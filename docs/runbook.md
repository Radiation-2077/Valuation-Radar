<p align="center">
  <a href="./runbook.md"><strong>简体中文</strong></a>
  &nbsp;|&nbsp;
  <a href="./en/runbook.md">English</a>
</p>

# 开发运维

本文记录本地开发时的启动、状态检查和常见故障处理。首次安装见 [Quick Start](QUICKSTART.md)，依赖版本见 [依赖说明](DEPENDENCIES.md)，可选离线 Skill 见 [Codex Skills](CODEX_SKILLS.md)。

> **适用范围：** 当前主要开发和验证目标是 A 股市场与 Linux。文中的 shell 与备份命令主要按 Linux 验证；非 A 股市场及非 Linux 环境尚未经过测试，请自行验证并承担风险。项目基于长线价值投资逻辑，强调以合理或便宜的价格买入好公司并长期持有，不适合短线投机使用。

## 启动

从仓库根目录启动全部开发进程：

```bash
pnpm dev
```

如依赖或数据库尚未初始化：

```bash
pnpm run bootstrap
pnpm dev
```

需要查看单个进程日志时，分别运行：

```bash
pnpm dev:api
pnpm dev:web
pnpm dev:worker
pnpm dev:scheduler
```

## 检查状态

```bash
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/api/v1/schedule
curl -s http://127.0.0.1:8000/api/v1/jobs
curl -s http://127.0.0.1:8000/api/v1/rankings?profile=balanced
```

Web 开发地址是 <http://127.0.0.1:5173>，API 文档是 <http://127.0.0.1:8000/docs>。

## 手动刷新行情

在 Web 的“更新中心”点击“立即刷新行情”，或调用：

```bash
curl -X POST http://127.0.0.1:8000/api/v1/jobs \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: manual-$(date +%s)" \
  -d '{"job_type":"market_refresh","scope":"all"}'
```

刷新任务依赖 worker。只启动 `pnpm dev:web` 时任务会一直排队。

每次行情请求会写入 `source_fetch_attempts`，响应内容保存到：

```text
storage/source_snapshots/
```

腾讯不可用时，worker 只会为缺失标的尝试新浪价格备用源。备用源不补齐未取得的 PE/PB。任务详情中的 `attempt_ids` 可用于定位每次重试和换源。

## 问 AI 配置

进入“更新中心”的“DeepSeek API 直连”面板配置 Token、聊天模型和估值判断模型。保存后无需重启 API；下一次问 AI 或估值判断会读取最新配置。

```bash
curl -s http://127.0.0.1:8000/api/v1/ai-settings/deepseek
```

响应只包含 `configured`、`token_hint`、两个模型名称和更新时间，不会返回完整 Token。文件保存在：

```text
storage/private/deepseek.json
```

问 AI 支持流式 Markdown、深度思考、联网搜索、按需上下文、跨标的查询、历史对话和节点修改重问。每次新回答会记录输入/输出 Token、首字等待和输出速度。未配置 Token 时接口明确报错，不会回退到其他 CLI。

## AI 重新估值

在估值详情点击“重新估值”。DeepSeek 返回判断后，由本地 Schema 和业务校验器验证；再执行确定性模型、卡片和发布包校验。全部通过后估值直接发布并重建排名，失败时保留上一版排名。

检查 API Token、聊天模型和估值判断模型：

```bash
curl -s http://127.0.0.1:8000/api/v1/ai-settings/deepseek
```

任务请求和响应位于：

```text
storage/valuation_work/job-{id}/*/judgment/deepseek.response.json
storage/valuation_work/job-{id}/*/judgment/deepseek.request.json
storage/valuation_work/job-{id}/*/judgment/deepseek.error.log
```

## 准备 valuation packet

从数据库中已有的行情、事实和来源快照构建 packet：

```bash
node scripts/python.mjs -m app.cli valuation prepare \
  --instrument-id 1 \
  --as-of 2026-12-01 \
  --run-id run-20261201-001 \
  --out storage/runs/run-20261201-001
```

若命令以退出码 2 结束，查看 `collection_result.json` 的 `blocking_errors`；不会生成 packet 或 summary。

证据查询：

```bash
node scripts/python.mjs -m app.cli evidence fact --id fact:123
node scripts/python.mjs -m app.cli evidence metric \
  --packet storage/runs/run-20261201-001/valuation_packet.json --id metric:pb
node scripts/python.mjs -m app.cli evidence snippet \
  --snapshot-id snap:456 --locator 'result.data[0].PARENTNETPROFIT'
```

snippet 最大返回 4000 字符；超限时响应标记 `truncated=true`。

## 数据库迁移

```bash
pnpm db:migrate
```

需要手工备份本地数据库时：

```bash
mkdir -p storage/backups
sqlite3 storage/app.db ".backup storage/backups/app-$(date +%Y%m%d-%H%M%S).db"
```

这一命令需要 `sqlite3` CLI；日常安装不要求该工具。

## 开发检查

```bash
pnpm lint
pnpm typecheck
pnpm test
pnpm build
```

端到端测试：

```bash
pnpm test:e2e
```

## 常见故障

| 现象 | 检查 |
|---|---|
| 任务一直排队 | worker 是否运行，查看 `jobs` 状态 |
| 页面显示旧排名 | 检查任务失败原因与腾讯行情源连通性 |
| 估值任务显示“更新受阻” | 检查 `error_code`、`attempt_ids` 和行情源；旧行情不会用于本次估值 |
| 响应错误 `response_too_large` | 检查 `SNAPSHOT_MAX_*_BYTES`，不要关闭上限后直接解析异常响应 |
| 宏观数据未更新 | 检查 `common/` 文件的 `updated_at` 和 `ttl_hours`；过期文件只用于诊断 |
| 财务事实状态为 `conflicted` | 检查两个来源的报告期、单位和原始 locator，不要手工改成平均值 |
| 中报/季报被当成全年 | 检查 `period_type`，中报和季报应为 `ytd`；TTM 只能由派生指标计算 |
| packet 准备返回 blocked | 查看 `collection_result.json` 的必需事实、时效、冲突和快照完整性错误 |
| judgment patch 被拒绝 | 检查 `base_judgment_sha256`、`packet_sha256` 和是否尝试修改受保护字段 |
| 章节缓存未命中 | 检查 input hash、model version 和 invalidated_at，不要仅凭 section key 复用 |
| judgment 显示 blocked | 查看 `llm_task_blocked.json`，确认证据引用、哈希或上下文范围；该情况不会生成 judgment |
| judgment 进程尝试联网 | 检查启动命令是否包含 `sandbox_workspace_write.network_access=false` |
| DeepSeek 返回 401/403 | 重新保存或清除 Token，并检查账户余额、模型权限和服务状态 |
| 判断结果结构校验失败 | 查看 `deepseek.response.json`、`deepseek.error.log` 和对应 `ai_runs` 记录 |
| API 不可达 | 检查 `127.0.0.1:8000/health` 和 `pnpm dev:api` 日志 |
| 页面不可达 | 检查 `127.0.0.1:5173` 和 `pnpm dev:web` 日志 |
| 估值未进入排名 | 查看任务的 `blocked`/`failed` 原因、run 状态和 publication bundle 校验结果 |
| 休市日未运行 | 调度配置中的交易日历与时区 |
