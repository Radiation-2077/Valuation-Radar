<p align="center">
  <a href="./architecture.md"><strong>简体中文</strong></a>
  &nbsp;|&nbsp;
  <a href="./en/architecture.md">English</a>
</p>

# 系统架构

> **适用范围：** 当前主要开发和验证目标是 A 股市场与 Linux。AI 估值逻辑本身不挑市场；非 A 股市场及非 Linux 环境尚未经过测试，请自行验证并承担风险。项目基于长线价值投资逻辑，强调以合理或便宜的价格买入好公司并长期持有，不适合短线投机使用。

## 运行单元

| 进程 | 职责 |
|---|---|
| `web` | Vue 3 + Naive UI 默认组件的 SPA，查询排名、同页详情、调度与复核状态 |
| `api` | FastAPI，只做查询和任务投递 |
| `scheduler` | 按交易日历检查计划并创建幂等任务 |
| `worker` | 执行行情刷新或 Codex 估值任务 |

开发环境由根目录 `pnpm dev` 同时启动四个进程。API 默认 `127.0.0.1:8000`，前端默认 `127.0.0.1:5173`。

## 数据边界

```text
只读输入
  LEGACY_DATA_DIR/*.json（默认 ../data）
  LEGACY_COMMON_DIR 或 storage/common/*.json

运行时事实源
  storage/app.db

不可变产物
  storage/source_snapshots/（按内容 SHA-256 寻址的原始响应）
  storage/staging/
  valuation packet / packet summary / collection result（由 prepare-valuation 输出）
```

数据库是 Web 查询事实源，数据卡是导入、导出和审计格式。前端完整详情直接从数据库动态渲染，不保存单标的 HTML。

## 关键表

| 表 | 说明 |
|---|---|
| `instruments` / `listings` | 标的与“标的 × 市场”上市单元 |
| `valuation_reports` | 不可变估值报告版本及发布状态 |
| `valuation_markets` | 分市场合理区间、收益、回撤与仓位 |
| `quote_observations` | 行情快照 |
| `macro_observations` | 利率、汇率和 AH 溢价等事实 |
| `source_fetch_attempts` | 每次外部请求、重试、换源和失败审计 |
| `source_snapshots` | 原始响应内容、哈希、时效和验证状态 |
| `adapter_health` | provider adapter 的连续失败与冷却状态 |
| `fact_observations` | 具体期间、口径和来源上的不可变标准化事实 |
| `analysis_section_cache` | 带输入哈希和模型版本约束的章节复用缓存 |
| `valuation_packet` 文件 | 通过 quality gate 后冻结的模型输入与来源引用 |
| `ranking_runs` / `ranking_entries` | 每轮排名及四维评分快照 |
| `schedule_settings` | 自动更新计划 |
| `job_runs` | 任务状态、幂等键和结构化结果 |
| `ai_runs` | Codex CLI 版本、日志和候选产物记录 |

## 排名更新

1. 选每个标的最新已发布估值版本。
2. 用最新行情计算当前安全边际。
3. 用最新宏观数据替代上一轮无风险利率。
4. 按现有 `investment-ranking` 口径计算三套排名。
5. 固化 `ranking_run`，不修改历史估值报告。

行情刷新发生部分失败时，可以保留已成功入库的报价，但默认不发布混合新旧价格的新排名。必需行情或宏观数据不满足时效时，保留上一版完整排名并显示更新受阻。

## Codex 估值

1. API 创建 `valuation_refresh` 任务。
2. worker 建立 `storage/staging/job-{id}/`。
3. 刷新行情并记录每个请求 attempt 和原始 snapshot；腾讯不可用时只允许对缺失标的调用已批准的新浪价格备用源。
4. 复制 `common/` 中的新鲜宏观缓存，写入上一版数据卡、最新行情证据和 prompt；过期缓存只用于诊断。
5. 财务、分红和历史估值 adapter 将原始响应解析为 fact；收入与归母净利润同时从指标接口和利润表接口核验。
6. `codex exec` 在隔离目录运行，提示其调用 `value-investing` skill；Codex 运行环境必须能看到该项目级或全局 Skill，见 [Codex Skill 安装](CODEX_SKILLS.md)。
7. Python 校验进程退出码、数据卡 schema、日期与标的名。
8. 候选报告以 `needs_review` 状态写入数据库。
9. 人工批准后才变为 `published`，随后重算排名。

## 估值 packet 准备

`python -m app.cli prepare-valuation` 从数据库已有的行情、事实和来源快照生成：

```text
collection_result.json
valuation_packet.json
valuation_packet_summary.json
```

quality gate 会检查必需事实、单位、期间、时效、来源冲突、跨源核验和原始快照完整性。任一必需项失败时只输出 blocked collection result，不生成 packet 或 summary。

当前 worker 仍使用原有 Codex 估值链。WP5–WP7 的独立服务已经可用，包括无网络判断、确定性组装、离线重放和局部重算；生产 worker 的主流程切换仍作为独立集成步骤，不能在重放或诊断未接通时提前切换。

当前生产切换提供两档：

- `VALUATION_PIPELINE_MODE=legacy`：默认值，只运行原有正式链路。
- `VALUATION_PIPELINE_MODE=shadow`：旧链路继续生成正式候选；随后用数据库事实运行新 packet quality gate 和 change detector，只把审计产物写入 `storage/shadow_runs/job-{id}/`。

shadow 默认停在 packet/change-set 审计，result 为 `awaiting_judgment`，不会自动消耗 Codex token。设置 `SHADOW_LLM_ENABLED=true` 后，才运行无网络 judgment；判断完成后按模型 registry 计划并执行所选模型，写入 `llm_judgment.json`、`model_results.json` 和 `calculation_trace.json`。模型输入必须来自 packet 事实或 judgment 假设，缺值形成结构化 blocked，不允许猜测。当前已为 PB-ROE、P/EV、正常化盈利 PE、Gordon 和 PEG 提供 point-in-time 输入计划。

分析模型完成后，影子流程继续运行合理区间、安全边际、预期收益、仓位档位、仓位价格阶梯和最大回撤模型，并尝试组装 schema 1.2 卡片。卡片还需要可溯源的 PE、税后股息率、PB 历史分位、宏观利率/汇率和 stress price；任一缺失时状态为 `card_blocked`。成功时写入 `card_assembly_input.json`、`card.json` 和 `validation_report.json`，状态为 `card_completed`。无论成功或阻塞，都不会创建 ValuationReport 或重算排名。

`SHADOW_SUPPLEMENTAL_REFRESH_ENABLED=true` 时，shadow 会在 packet 前显式刷新东方财富 A 股估值历史和分红数据；默认关闭，避免普通影子运行产生额外网络请求。估值历史 normalizer 会按当时已有 PB 序列计算 `valuation.pb_percentile`。税前股息率可通过版本化 `after_tax_dividend_yield` 模型按 judgment 税率换算。宏观 `rf_cny`、`rf_usd`、`usd_cny` 和 `hkd_cny` 从当时可用的 MacroObservation 注入 packet，并保留 observation 引用。

状态为 `card_completed` 时，影子流程会生成完整 `publication_bundle.json` 到 `storage/shadow_bundles/`，包含 packet、change set、judgment、模型、trace、卡片、验证报告、上下文、token usage、attempt 和原始来源快照。该 bundle 可执行与正式发布包相同的 verify/replay，但仍不会写入正式 `valuation_runs`、ValuationReport 或排名。

每次 shadow 运行还会写入统一 `valuation_runs` 审计索引，状态使用 `shadow_completed`、`shadow_card_blocked`、`shadow_awaiting_judgment`、`shadow_blocked` 或 `shadow_failed`。这些记录没有 ValuationReport，不会被复核或排名查询视为正式估值。任务会通过 `related_valuation_run_id` 关联 shadow run；`GET /api/v1/instruments/{id}/valuation-runs` 可列出运行历史，run detail、changes 和 replay 可直接使用 shadow run ID。正式版本仍拥有独立 published run。

开发环境可使用 `python -m app.cli valuation shadow --instrument-id <id> [--llm] [--supplemental] [--force-judgment]` 运行单次试点。普通运行在变更集不需要 LLM 时复用上一版 judgment；`--force-judgment` 只在人工明确要求重新评估时生效，会在产物中保留 `change_set.judgment_override.json` 和 `judgment_forced=true`。真实招商银行试点已跑通 accepted packet、无网络 judgment、A/H 市场模型、完整卡片、replayable bundle 和 trace 校验。

当前 A/H 卡已支持市场级模型结果：`model_result.market` 和 `model:id@A` / `model:id@H` 引用区分同一模型的不同市场计算。每个市场分别用当地价格、CNY 汇率、EPS、BPS、DPS、税率和必要回报率计算 PE/PB、合理区间与税后股息率；H 股随后由版本化汇率转换模型折算为港元，跨市场章节使用名义 A/H 溢价模型。A/H 不会复用同一个市场数值。

必要回报率采用保守、显式的市场级假设：`required_return_a` 默认 11.5%，`h_share_premium` 默认 1.0%，`required_return_h` 必须等于两者之和，默认 12.5%。judgment 校验会拒绝三项不一致的组合；旧 judgment 只有 `required_return` 时，系统会保留旧字段用于审计，同时显式补入上述三个市场级假设。新 judgment 仍由 LLM 提供假设及证据，但这些折现参数不参与任何财务事实生成。

judgment 的 `model_selection` 只允许选择分析模型（PB-ROE、P/EV、正常化 PE、Gordon、PEG）；市场估值、汇率转换、合理区间、安全边际、收益、仓位和回撤模型由确定性计划器统一追加。每个分析模型还声明自己的专属假设，例如正常化 PE 必须提供 `fair_pe_low/mid/high`，P/EG 必须提供 `growth_pct`。复用旧 judgment 前会重新执行这项准入校验；失效 judgment 即使输入事实未变化，也会升级为需要 LLM 刷新。

东方财富 `RPT_VALUEANALYSIS_DET` 仍不覆盖 H 股，因此 H 股 PB 分位改为可重算的派生事实：Tencent 提供最多 60 个月未复权 H 股月收盘价，Frankfurter 提供对应历史 HKD/CNY，东方财富财务指标提供 `REPORT_DATE/NOTICE_DATE/BPS`。每个观测日只使用公告日已经到达的 BPS，按 `H 收盘价 × HKD/CNY ÷ BPS` 计算 PB，再对可见历史计算分位；至少需要 36 个月、最新价格不超过 7 天，且三路来源都保存独立 attempt 和原始快照。该事实标记 `available_at_basis=inferred`、`backtest_eligible=false`，metadata 保存样本量、汇率日期、BPS 报告期与公告日、三路 snapshot/attempt 和序列哈希。它与 A/H 模型使用同一 A 股报表 BPS 口径，不借用 A 股 PB 分位。

宏观采集现已可从中国债券信息网读取中国 10Y 国债即期收益率，从 FRED `DGS10` 读取美国 10Y，从 Frankfurter 读取 USD/CNY 和 USD/HKD 并派生 HKD/CNY。成功、同源重试失败和解析失败都会写入 `source_fetch_attempts`；存在响应体时同时保存原始快照，HTTP、网络、空数据和 schema 漂移使用稳定错误码。仅瞬时错误执行有限同源重试，不可重试错误直接形成结构化 issue。当前源失败时，同一指标只有 10 天时效内的完整旧值可以复用，并通过 `supplemental_refresh.reused_keys` 明确标记；超期值、未来日期和部分指标都不会进入新 packet，也不使用评分层默认利率。当前尚未接入语义等价的独立备用 provider，因此超出缓存时效后仍会诚实阻塞。真实招商银行补充采集现已生成完整 A/H 卡片和可重放 bundle，H 股 PB 分位为 40%，bundle replay 与 trace 校验均通过。

财务 normalizer 现在同时生成 TTM 口径：EPS 与归母净利润按“上年年报 − 上年同期 YTD + 本期 YTD”计算，ROE 用 TTM 归母利润除以期初期末平均归母权益，每股现金分红汇总近 365 天已实施的除息事件。market valuation、PB-ROE、正常化 PE 和 PEG 优先使用较新的 TTM 字段，不再把季度 YTD 或单次分红当作年度值。packet summary 的证据索引按宏观、A/H 行情、核心 TTM 财务、分红和估值分位优先选择，并保证宏观事实进入 judgment 可见范围。第一次出现 TTM 财务口径会触发 judgment 刷新。

采用保守市场级折现率后，真实招商银行 shadow 的 A 股合理中枢为 46.71 元、H 股为 54.93 港元；旧卡分别为 47.80 元和 53.50 港元，差异收敛到约 2%–3%。A/H PE 为 7.25/7.64 倍，旧卡为 7.24/7.88 倍；A/H 历史分位为 10%/40%。确定性指标、折现口径和旧卡已基本对齐，新链路可继续作为生产 `new` 模式的候选实现，但仍需用其他金融股和普通行业标的完成多路径试点后再切换。

当前真实多路径试点结论：金融 A/H 路径可生成完整卡片和可重放 bundle；宁德时代周期路径已完成 judgment、正常化盈利及 A/H 市场模型，但 H 股上市历史不足 36 个月，卡片按规则阻塞在 H PB 分位；香港证券 ETF 在 packet 阶段因缺少可追溯的代表 PB 而阻塞；真实标的中尚无稳定增长路径样本。因此仍不能切换生产 `new` 模式，下一步必须补齐 ETF 成分权重/PB 与历史分位来源，并增加稳定增长真实标的。

证据查询同时兼容完整 packet 和 packet summary 的 `key_metrics`；快照读取优先使用 `Content-Type` charset，并只在检测到 gzip magic bytes 时解压，避免把已经由 HTTP 客户端解压的正文再次按 gzip 解码。

shadow 结果只进入 `job_runs.details.shadow_pipeline`，明确设置 `candidate_created=false`、`ranking_modified=false`。影子 packet、judgment、模型或内部异常不会覆盖旧链路结果，也不会进入复核队列。

`new` 模式现已支持单标的确定性候选发布：worker 运行 packet、judgment、模型、卡片和 publication bundle，只有状态为 `card_completed` 时才导入为 `needs_review` 报告并创建正式 `awaiting_review` run；数据阻塞、模型阻塞和卡片阻塞只保留 `new_runs/` 审计，不创建报告或修改排名。批准后继续复用现有复核、发布和排名链。ETF 路径暂时明确返回 `unsupported_path`，TODO 见 `docs/etf-valuation-todo.md`。

## 确定性模型引擎

`apps/api/app/valuation/registry.py` 是模型、公式版本、输入要求、输出字段和展示 LaTeX 的唯一注册表。执行器只调用显式 Python 函数，不接受运行时表达式或 LLM 生成的代码。

每次模型执行生成：

- `model_result`：版本、参数、输入哈希、数值输出和计算节点；
- `calculation_trace`：模型版本、输入哈希、全部节点和 trace 哈希。

当前已注册安全边际、预期收益、仓位节奏、仓位价格阶梯、最大回撤、PB-ROE、正常化盈利 PE、EV/EBITDA、ETF 调和 PB、净值折溢价、指数分位、Gordon、PEG、P/EV 和 A/H 溢价分解模型。模型结果通过 `valuation/card_builder.py` 接入 schema 1.2 卡片组装。

## 增量 LLM 上下文

`change_detector` 在模型执行前后分两次判断：

- pre-model：价格、财务期间、重述、公式版本和路径分类变化决定是否需要 judgment LLM；
- post-model：实际模型输出、结论阈值和风险逻辑决定是否需要刷新叙述章节。

需要 LLM 时，上下文目录只写 packet summary、pre-model change set、筛选后的上一版 judgment、受影响证据、允许的模型/工具和 prompt。完整 packet、未变化章节和全量快照不会进入 LLM 工作目录。

章节缓存只有在输入哈希和模型版本全部一致时才能复用。judgment patch 必须匹配当前 judgment 与 packet 的基准哈希，并且只能修改允许的判断字段。

判断层使用独立 `CodexJudgmentExecutor`，启动参数强制 `sandbox_workspace_write.network_access=false`。Codex 只输出 `llm_task_result_v1` envelope；服务端再把 completed payload 校验为完整 judgment 或增量 patch。路径、模型、假设范围和证据引用在落盘前全部复核。

判断服务把 context 文件写入独立目录，启动 Codex 后读取 `llm_task_result.json`：

- `completed`：首次分析写入 `llm_judgment.json`，增量分析先校验 patch 基准哈希再写入 `llm_judgment_patch.json` 和更新后的 judgment；
- `blocked`：只写 `llm_task_blocked.json`，不生成 judgment；
- 任何路径、模型、假设范围、证据引用或 schema 校验失败都不会产生有效 judgment。

usage、prompt hash、packet hash、context manifest 和受影响章节可写入 `ai_runs`。当前 worker 尚未切换到该判断服务。

## 确定性卡片与发布包

`valuation/card_builder.py` 只接受 accepted packet、已校验 judgment 和同 run 的 model results。价格可以来自事实或指标，但合理区间、安全边际、预期收益、回撤和仓位价格必须解析到模型输出；任何缺值或无来源引用都会返回结构化 `blocked`，不会填零或让 LLM 补数。

judgment 现在同时包含行业阶段、市场确定性、风险说明、结论和置信度。它们属于定性判断，不能生成财务事实或估值数值。质量、周期、风险和结论章节可以按稳定 section key 复用缓存；复用内容和重新生成内容使用同一规范化 JSON 写出。

`valuation/publication.py` 原子写入 `storage/runs/<run>/`：

```text
run_manifest.json
collection_result.json
source_attempts.json
source_snapshot_manifest.json
valuation_packet.json
valuation_packet_summary.json
change_set.pre_model.json
change_set.json
context_manifest.json
card_assembly_input.json
llm_usage.json
llm_judgment.json
model_results.json
calculation_trace.json
card.json
validation_report.json
publication_bundle.json
snapshots/*
```

所有 JSON 使用 UTF-8、排序键、紧凑分隔符和单个尾换行。manifest 记录每个 bundle 文件的字节数和 SHA-256，bundle hash 是去掉自身哈希后的 manifest 规范化字节哈希。写入顺序为 staging、自校验、原子重命名，再执行数据库事务；数据库失败时正式目录会被标记 `.orphan`，不会出现可审批但缺文件的候选。

`valuation_reports.valuation_run_id` 关联新发布的 run。批准新报告时会重新校验 bundle hash、逐文件 hash、schema 1.2、packet/judgment/model/trace 血缘和快照完整性；没有 `valuation_run_id` 的历史报告仍按原有流程审批。`blocked`、`failed` run 不进入复核队列，也不触发排名重算。

仅价格、利率、汇率或模型输出变化且结论未跨档时，`carry_forward_judgment` 可以保留原判断并只重绑定 packet hash；任何要求 LLM 复核的变更都会拒绝该快捷路径。

## 离线重放、差异与阻塞诊断

`valuation replay --bundle ...` 会先验证 publication bundle，再使用 model result 中冻结的 `input_values`、`input_refs` 和 `parameters` 重新调用版本化 Python 模型，重建 calculation trace 和卡片。重算模型、trace 或卡片与 bundle 任一字节不一致时命令失败。

`valuation verify-trace` 校验 packet hash、judgment 绑定、模型版本、输入哈希、参数哈希、缓存键、事实/指标/假设/宏观引用、节点哈希和 trace 哈希。模型缓存键固定为：

```text
sha256(input_hash + model_version + parameters_hash)
```

`valuation changes` 比较两次 run 的 fact、derived metric、assumption、model output 和卡片文字，列出复用章节、失效章节及变更原因。根据 change set 和 `llm_usage.json` 可以判断纯价格更新是否确实为 0 次 LLM 调用。

`valuation explain-blocked` 只读取 blocked/failed run 的 collection result、run manifest、validation report、attempt 和 snapshot 链，返回主错误、可重试性、证据和修复建议，并明确 `replayable=false`。它不会把失败 run 伪装成有效估值。

CLI 其他入口：

```bash
python -m app.cli valuation prepare ...
python -m app.cli valuation judge ... [--dry-run]
python -m app.cli valuation calculate ...
python -m app.cli valuation assemble ...
python -m app.cli valuation replay --run-id ... | --bundle ...
python -m app.cli valuation verify-trace --run-id ... | --bundle ...
python -m app.cli valuation changes --from-run ... --to-run ...
python -m app.cli valuation budget --run-id ... | --bundle ...
python -m app.cli valuation explain-blocked --run-id ...
```

## Run 审计页与投资回测

`GET /api/v1/valuation-runs/{run_id}` 返回一次运行的 packet、fact、derived metric、来源快照、assumption、model result、calculation trace、公式卡和 card。`fact_id`、`metric_id`、`model_id` 查询参数分别过滤证据和计算链；`GET /api/v1/valuation-runs/compare` 返回两次发布的输入与文字差异。

估值详情页对带 `valuation_run_id` 的新卡显示“证据链 / 计算链”入口；任务列表对已关联的运行显示“查看”入口。抽屉展示运行状态、上一版可用性、阻塞错误、attempt/snapshot 链和产物哈希。blocked/failed run 明确显示为不可重放，不会把旧卡显示成本次结果。

公式卡从当前模型 registry 读取 `formula_id`、版本、LaTeX、输出代入值和节点，因此可以从合理区间继续追到模型输入事实与假设。

`app/services/backtest.py` 区分投资回测和审计回放。回测必须提供按日期冻结的历史证券池；每个 rebalance 日只对池内标的生成 point-in-time packet，事实必须满足 `available_at <= signal_date`，行情必须满足 `observed_at <= signal_date`。未来价格只用于计算固定持有期后的投资结果，不能进入选股或估值输入。

回测配置固定 rebalance 间隔、持有天数、双向交易成本和基准 listing，并输出每个期间的选中标的、被阻断标的、组合收益、基准收益、超额收益及 0 次 LLM 调用记录。历史证券池由外部快照显式提供，不能从当前 `enabled` 标的反推，避免幸存者偏差。

## 问 Codex 与按标的对话

项目级 `.codex/skills/valuation-explain` 是独立只读解释 skill。每次解释会把该 skill 单独复制到临时上下文目录的 `.codex/skills/valuation-explain`，Codex 从该目录启动并继续强制 `sandbox_workspace_write.network_access=false`，因此不会加载联网估值 skill 或项目中的其他 skill。

解释上下文只包含当前 instrument、已发布 run、packet summary、选中 evidence、相关 model result/node、trace、假设、风险判断和最近对话。完整的其他标的、历史卡、数据库和任务接口都不会进入工作目录。requested refs 必须属于当前 run；输出必须通过 `explanation_v1` 校验，任何越界引用、run 错配或无模拟的 what-if 都会阻塞。

API：

```text
GET    /api/v1/instruments/{instrument_id}/ask-codex/conversations
POST   /api/v1/instruments/{instrument_id}/ask-codex/conversations
GET    /api/v1/instruments/{instrument_id}/ask-codex/conversations/{id}
POST   /api/v1/instruments/{instrument_id}/ask-codex/conversations/{id}/messages
DELETE /api/v1/instruments/{instrument_id}/ask-codex/conversations/{id}
```

会话按 `instrument_id` 隔离，每条消息绑定发送时的 valuation run。新 run 发布后只更新会话的“当前版本”提示，旧消息、旧引用和回答保持原样，不静默替换。消息保存 content blocks、grounding status、skill/version、context manifest/prompt/explanation hash、模型版本和 token usage；删除采用软删除，不影响估值、审批、排名或 publication bundle。

前端在估值详情提供“问 Codex”，在证据链抽屉中可针对事实、公式节点、假设和风险判断发起问题。抽屉支持选择历史对话、显示版本过期提示和引用块；解释故障不会阻塞估值发布。

只读证据查询：

```bash
node scripts/python.mjs -m app.cli evidence fact --id fact:123
node scripts/python.mjs -m app.cli evidence metric \
  --packet storage/runs/run-x/valuation_packet.json --id metric:pb
node scripts/python.mjs -m app.cli evidence snippet \
  --snapshot-id snap:456 --locator 'result.data[0].PARENTNETPROFIT'
```

## 失败策略

- 行情源部分失败：批处理任务标记 `partial`，已取得的行情仍可入库；单标的估值缺少任一必需市场时标记 `blocked`。
- 整轮没有有效行情：任务失败，旧排名保持可读。
- 存在历史行情但本次刷新失败：不得复用旧行情执行估值，任务标记 `blocked`。
- 主源失败：只对缺失标的调用已批准备用源；备用价格不自动补齐 PE/PB 等未取得字段。
- 原始响应超过体积限制：记录 `response_too_large`，不解析为 fact。
- 宏观缓存过期：不从缓存导入当前值，保留缓存用于诊断。
- 财务事实冲突：记录 `conflicted`，不取平均、不取最新、不取主源，估值准备阶段必须阻塞。
- 报告期累计值：中报/季报保留为 `ytd`，TTM 和单季值通过显式算法派生，不覆盖原始事实。
- Codex 超时、退出异常或产物非法：候选被拒绝，不进入排名。
- 同步/调度重复触发：数据库幂等键阻止重复任务。
