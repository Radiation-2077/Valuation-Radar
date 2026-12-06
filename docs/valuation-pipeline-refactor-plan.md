# 估值数据链路重构实施计划

> 文档状态：可执行方案（WP0–WP9、shadow 真实试点、A/H 市场级模型、宏观来源、H 股历史分位、TTM 财务口径、市场级折现率和 `new` 单标的候选发布已实现；WP10 质量五维与确定性评分重构、ETF 与稳定增长真实试点待补）
> 目标读者：后续接手的软件开发 LLM、Codex、人类维护者  
> 适用仓库：`valuation-web`  
> 核心目标：拆分、复用、可追溯、更新友好，并让日常更新尽可能少消耗 LLM token

## 0. 给执行型 LLM 的总指令

这不是一次“重写整个项目”的任务。应按本文的工作包顺序逐段改造，每个工作包可独立合并、测试和回滚。

执行时必须遵守以下规则：

1. 先读 `README.md`、`docs/architecture.md`、本文件，再读本次工作包涉及的代码和测试。
2. 一次只完成一个工作包。不要同时重写数据层、模型层和前端。
3. 不破坏现有 Web、排名和历史数据卡读取能力。
4. 所有数据库变更必须通过 Alembic migration，禁止运行时修改生产表结构。
5. 所有外部数据必须保存原始响应或可复现引用，并记录来源、抓取时间、数据日期和内容哈希。
6. 所有确定性数值必须由 Python 计算。LLM 不得直接生成财务事实、估值倍数、合理价格、安全边际、预期收益或排名分数。
7. LLM 只能输出结构化判断、假设、解释和叙述；输出必须通过 JSON Schema 和业务校验。
8. 改动模型公式时必须升级 `model_version`，并增加黄金样本测试。
9. 新增数据源时只能通过 provider adapter，不能在模型或 prompt 中直接写 HTTP 请求。
10. 每个工作包结束前运行相关测试；最终交付必须通过：

```bash
pnpm test
pnpm lint
pnpm typecheck
pnpm build
```

涉及端到端流程时额外运行：

```bash
pnpm test:e2e
```

11. 如果发现本计划与现有契约冲突，以“不破坏历史可读性、不产生不可追溯数值”为优先，并在 PR 中记录取舍。
12. 不要引入通用表达式引擎或允许 LLM 执行任意代码。模型应使用显式 Python 函数和注册表。
13. 不要只增加文档字段而没有执行逻辑。结论字段必须能追到事实或公式。
14. 不要在没有历史快照的情况下声称可以严格回测。先区分“审计回放”和“投资回测”。
15. 数据获取失败时只能在预先批准的 adapter 之间有限重试和换源，不能回退到 LLM 联网、旧行情、过期缓存、空值、零值或主观估算。
16. 估值 run 是原子边界。任一必需事实未通过获取、解析、时效和交叉核验时，必须生成结构化 `blocked` 结果；不得生成 packet、候选卡或新排名。
17. 已发布卡和历史版本保持可读，不得因新 run 失败而改写或删除。失败、阻塞和内部异常必须使用不同状态和稳定错误码。
18. 每次网络请求、原始响应、解析结果、重试、换源和最终采用/拒绝决定都必须可审计；失败路径与成功路径同等重要。
19. Ask Codex 是后续独立能力，必须使用 `valuation-explain` skill 只读解释已发布 run；不得复用联网估值生产流程，不得修改 fact、model、card、ranking 或 bundle。

---

## 1. 当前基线

### 1.1 现有主链路

```text
Vue Web
  -> FastAPI / scheduler / worker
  -> SQLite

估值任务：
worker
  -> 刷新腾讯行情
  -> 创建 storage/staging/job-{id}/{instrument}/
  -> 写入 evidence.json、previous_card.json，复制 common/
  -> 启动联网 Codex
  -> Codex 调用 value-investing skill，自行取数、计算、生成完整卡片
  -> schema/语义校验
  -> needs_review
  -> 人工批准
  -> published
  -> 排名重算
```

关键代码：

- 估值任务编排：`apps/api/app/services/revaluation.py`
- Codex 执行器：`apps/api/app/integrations/codex.py`
- 数据卡导入：`apps/api/app/services/importer.py`
- 数据卡校验：`apps/api/app/services/card_contract.py`
- 排名评分：`apps/api/app/domain/scoring.py`
- 数据库模型：`apps/api/app/models/entities.py`
- 当前数据卡契约：`.codex/skills/value-investing/references/card-v1.2.schema.json`

### 1.2 已具备的能力

- 数据卡版本和最终内容 SHA-256。
- 候选估值人工复核发布闸门。
- Codex prompt、stdout、stderr 和任务事件留档。
- 行情和宏观专用快照表。
- 三套风险偏好排名快照。
- schema 1.2 的跨字段一致性和 ETF 部分计算校验。

### 1.3 当前主要问题

1. `evidence.json` 只包含有限行情、宏观和标的信息，不足以支撑完整估值复算。
2. 财务文本、财报接口原始响应、历史估值序列、指数权重、分红记录等没有统一原始快照。
3. LLM 仍负责联网、选择方法、数值计算和卡片组装，结果不可重复。
4. `model_modules` 只是展示标签，没有可执行模型定义。
5. 数据卡来源表结构不统一，数值无法一一追到原始事实。
6. 公式字段是展示文本，校验器不会按公式复算绝大多数结果。
7. 没有 point-in-time 事实，无法保证历史分析不引用后来修订的数据。
8. LLM 运行记录缺少输入包、模型版本、代码版本和输出哈希等复现信息。
9. 估值主流程集中在 `revaluation.py`，准备、执行、校验和导入高度耦合。
10. 当前只能审计最终卡片，不能离线重放整次估值。
11. 行情刷新完全失败但数据库存在历史报价时，当前流程仍可能继续执行；旧报价没有被明确标记为不可用于本次估值。
12. 腾讯 HTTP 200 空响应、HTML 错误页、编码异常或字段位置变化时，当前解析器不总能产生明确错误。
13. `common/` 宏观数据导入没有统一执行 TTL 校验收口，排名还可能在无风险利率缺失时使用默认常量。
14. 当前只有“无任何历史报价且刷新失败”的测试，没有覆盖“有历史报价但本次取数失败”、跨源冲突、过期缓存和部分批次失败。

---

## 2. 目标原则

### 2.1 数据分层

```text
外部来源
  -> source_fetch_attempt（每次请求、重试与错误）
  -> source_snapshot（捕获到的不可变响应内容）
  -> fact_observation（标准化事实）
  -> derived_metric（通过版本化公式计算的衍生指标）
  -> valuation_packet（冻结的 LLM/模型输入包）
  -> llm_judgment（判断和假设，不含确定性数值）
  -> model_result（确定性计算结果）
  -> calculation_trace（输入、参数、公式和输出的关系）
  -> card（前端展示接口）
  -> publication_bundle（发布时冻结的完整审计包）
```

### 2.2 三个接口必须分离

| 接口 | 用途 | 谁写入 | 谁消费 |
|---|---|---|---|
| `valuation_packet` | 固化后的数据与模型输入 | 数据管线 | LLM、模型引擎、人工复核 |
| `model_result` / `calculation_trace` | 确定性计算与审计 | 模型引擎 | 卡片组装器、Web 审计页、回测 |
| `card` | Web 排名和详情展示 | 卡片组装器 | 现有 API/Web、排名 |

禁止让 LLM 直接写最终卡片中的确定性数值。

### 2.3 版本化

以下对象都必须有版本：

- provider adapter
- parser
- normalization rule
- metric formula
- valuation model
- LLM prompt
- output schema
- card schema
- ranking algorithm

每次估值运行至少记录：

```text
run_id
instrument_id
analysis_date
as_of
packet_sha256
code_commit
registry_version
model_versions
prompt_sha256
llm_model
output_sha256
```

### 2.4 更新友好

更新依赖时只让受影响的下游失效：

- 原始快照更新 -> 对应的 fact 失效。
- fact 更新 -> 引用它的 metric、model result 失效。
- assumption 更新 -> 只重跑依赖该 assumption 的模型。
- model version 更新 -> 只重算使用该模型的报告。
- 展示文案更新 -> 不重跑数据与模型。

第一版不必实现通用 DAG 调度器，但计算 trace 必须包含稳定的 `node_id`、输入哈希和依赖引用。

### 2.5 LLM token 友好更新

“更新友好”不仅是数据重算快，也包括更新时不要把整份报告、整份 packet 和全部证据再次塞给 LLM。

必须区分四种更新：

| 更新类型 | 示例 | 预期 LLM 消耗 |
|---|---|---|
| 纯数值更新 | 每日价格、汇率、短期利率变化 | 0 次 LLM 调用；脚本重算 |
| 局部事实更新 | 新季报、单条行业数据变化 | 一次增量判断；只提供变更集和受影响章节 |
| 结构性更新 | 新财报年度、分类变化、关键逻辑破坏 | 对受影响章节重新分析，不默认重写全文 |
| 首次估值或模型新增 | 新标的、新模型版本 | 完整但仍是压缩后的上下文 |

LLM 更新流程应为：

```text
previous publication
  + previous judgment
  + current deterministic results
  + change_set.json
  + affected_evidence（按需）
  -> LLM 输出 judgment_patch
  -> 脚本重算模型
  -> 脚本更新受影响叙述章节
  -> 组装新卡片
```

核心规则：

1. 价格变化只影响现价、安全边际、情景偏离、预期收益和排名时，不调用 LLM。
2. 利率、汇率等只影响确定性计算时，不调用 LLM。
3. 定性事实没有实质性变化时，复用上一版判断，只允许 LLM 输出变更字段。
4. LLM 默认不读取原始 JSON、HTML 或 PDF，只读取 packet 摘要和引用。
5. 需要展开证据时，通过受控本地查询接口按 `fact_id`、`metric_id` 或 `snapshot_id` 拉取有限片段。
6. 不把未变化章节的正文重新发给 LLM。章节应以稳定 `section_key` 缓存。
7. 不把全部来源表复制到 prompt。来源默认只给 ID、日期和一句话摘要。
8. prompt 的稳定部分放在前面，易变化的 packet delta 放在后面，以便适配支持 prompt caching 的模型服务。
9. 每次 LLM 调用都记录输入 token、缓存 token、输出 token 和上下文清单，便于后续优化。

建议的上下文分层：

| 层级 | 内容 | 默认策略 |
|---|---|---|
| L0 `run_brief` | 标的、日期、上一版结论、变更类型、受影响章节 | 始终提供，保持极小 |
| L1 `packet_summary` | 核心事实、衍生指标、数据质量、候选路径 | 首次提供；更新时只提供变更摘要 |
| L2 `section_evidence` | 某个质量、周期或风险判断所需的证据片段 | 仅在对应章节需要重算时提供 |
| L3 `raw_snapshot` | 原始 API、HTML、PDF、XLS | 默认不给 LLM，通过工具按需查询 |

上下文预算应由配置控制，而不是散落在 prompt 中。初始默认值建议：

```text
run_brief_max_tokens: 800
judgment_context_max_tokens: 8000
section_evidence_max_tokens: 4000
narrative_context_max_tokens: 4000
max_snapshot_snippet_chars: 32000
```

这些值通过 `ContextManifest` 记录和调整。不能为了省 token 删除关键证据；应通过分层和按需展开降低消耗。

### 2.6 更新的影响分级

新增 `change_detector.py`，比较上一发布 bundle 与本次 packet/计算结果，生成稳定 `change_set`。

变更类型至少包括：

```text
price_changed
fx_changed
rate_changed
new_financial_period
financial_restatement
dividend_changed
industry_evidence_changed
valuation_history_changed
index_weight_changed
model_version_changed
assumption_overridden
classification_changed
copy_only
```

每个变更必须包含：

```json
{
  "phase": "pre_model",
  "change_type": "new_financial_period",
  "node_refs": ["fact:net_profit_2026q3"],
  "affected_metrics": ["eps_ttm", "roe_normalized"],
  "affected_models": ["pb_roe"],
  "affected_sections": ["quality", "valuation-a", "conclusion-a"],
  "materiality": "high",
  "requires_judgment_llm": true,
  "requires_narrative_refresh": null,
  "reason": "出现新报告期，可能改变正常化盈利和投资逻辑"
}
```

影响规则集中配置，不允许每次由 LLM 自行判断是否需要读取全量上下文。

---

### 2.7 数据获取、解析失败与兜底逻辑

本节是实施硬约束。“兜底”只表示在预先批准的来源之间执行有限重试、换源和交叉核验，不表示降低数据质量后继续出卡。

#### 2.7.1 两个不同的原子边界

| 流程 | 原子性 | 允许部分成功 | 失败后的行为 |
|---|---|---|---|
| 单标的估值 run | 整个估值输入必须完整 | 否 | 标记 `blocked`，不调用 LLM、不生成 packet/card、不改排名 |
| 全市场行情刷新 | 每个标的/市场可独立成功 | 是 | 已成功数据可入库，任务标记 `partial` 并保留逐项错误 |
| 历史回测批次 | 每只证券、每个日期独立 | 是 | 单点阻塞不污染其他点，但必须记录排除原因 |

单标的估值只要缺少一个必需市场、一个必需事实或一个必需交叉验证结果，就阻塞整个 run。不得生成“只含 A 股的 A+H 卡”“缺少 ROE 的银行卡”或“只更新部分数值但保留旧结论”的候选卡。

#### 2.7.2 复用、缓存与兜底的边界

以下行为允许：

- 本次请求成功，且响应通过编码、结构、字段、时效和语义校验。
- 使用仍在 TTL 内的通用宏观缓存，并记录缓存文件、`updated_at`、数据 `as_of` 和原始快照。
- 复用上一轮已通过校验、仍符合 freshness policy 的财务事实；复用不代表重新抓取成功，必须携带原 `fact_id` 和 `source_snapshot_id`。
- 主源发生可重试故障后，换到同一语义契约的备用源；备用源仍须完成相同校验和交叉核验。

以下行为禁止：

- 用历史行情替代本次行情。
- 用过期 `common/` 缓存继续估值或排名。
- 用 `null`、`0`、“未获取”、空数组或字符串占位绕过缺失。
- 用拒绝状态、旧模型或旧判断中的数值沿用本次结果。
- 在 collector 失败后让 LLM 联网补取或凭记忆补数。
- 把部分 batch 解析结果当成完整 batch。
- 因为“差异不大”而忽略两个来源的冲突。
- 用默认利率、默认质量分或默认估值倍数补缺。

每类必需事实必须声明 `freshness_policy`、`crosscheck_policy` 和 `fallback_policy`。没有显式策略的事实不能进入 packet。

建议的首版时效口径：

| 数据类别 | 当前值来源要求 | 缓存/历史值规则 |
|---|---|---|
| 实时行情 | 必须由本次 run 的行情 collector 成功取得 | 历史 `QuoteObservation` 仅用于审计，不能替代本次报价 |
| 无风险利率、汇率、AH 溢价 | 优先使用未过期 `common/`；过期或缺失时联网 | 过期缓存只用于诊断 |
| 财务事实 | 使用 point-in-time 最新已确认报告期 | 报告期和 `available_at` 未变化时可复用；若预期有新披露但无法确认，必须阻塞 |
| 历史估值/分红序列 | 可复用相同 `as_of` 下已验证事实 | 源站无法刷新但已有完整历史的，是否允许复用由 `freshness_policy` 明确决定 |
| 指数权重、ETF 净值 | 由本次要求的更新频率决定 | 超出允许年龄或权重日期不一致即阻塞 |

“市场休市”不是使用过期数据的理由。休市日 collector 仍应成功返回最近收盘快照；如果连该快照也无法取得，本次估值阻塞。

#### 2.7.3 请求记录、快照和事实的三层关系

每次外部请求都创建一个 `source_fetch_attempt`，包括成功请求、重试、换源、超时、非 2xx、空响应和解析失败。批量跨标的请求的 `instrument_id`/`market` 可以为空，单标的事实阻塞结果仍必须带明确标的。attempt 记录：

```text
attempt_id
run_id
adapter_id + adapter_version
provider
metric_group
instrument_id / market / period
request_fingerprint
attempt_number
started_at / finished_at
http_status
outcome
error_code
error_message
retryable
snapshot_id（若捕获到字节）
```

只要收到响应字节，就写入内容寻址的 `source_snapshot`，即使内容无效。这样 HTML 错误页、截断 JSON 和源站变更也能复现。`source_snapshot` 至少有：

```text
captured
validation_passed
validation_failed
```

只有 `validation_passed=true` 的快照可以作为 fact 的证据。没有响应字节的连接失败只保留 attempt，不伪造空快照。

事实只能引用已通过校验的快照。不能先写 fact，再依赖后续质量检查“补救”。

#### 2.7.4 获取与解析的统一校验流水线

collector 必须按以下顺序处理，任一步失败都不能降级为有效数据：

1. **传输**：DNS、连接、TLS、超时、HTTP 状态。
2. **内容存在性**：响应不能为空；批量请求必须至少包含一个请求符号。
3. **内容类型与编码**：JSON 必须是 JSON，HTML 错误页/challenge 页面不得进入 parser；编码失败不得使用替换字符掩盖。
4. **响应 envelope**：顶层结构、分页信息、错误码、数据数组必须存在。
5. **记录完整性**：每个必需 symbol/证券都必须有记录，不能只满足“命中部分记录”。
6. **字段契约**：必需字段、类型、范围、单位和字段数量必须存在；腾讯 A/H 字段位置按市场分别校验。
7. **时间口径**：`observed_at`、报告期、数据日期、`available_at` 必须合法且满足 `as_of`。
8. **语义校验**：价格为正、每股指标口径一致、累计/单季/TTM 不混用、比例范围合理。
9. **交叉核验**：按 `crosscheck_policy` 比较独立来源或独立推导路径。
10. **原子提交**：整批必需记录通过后才提交 fact；失败批次不留下可用 fact。

首版稳定错误码：

| 错误码 | 含义 | 是否重试同源 | 后续动作 |
|---|---|---|---|
| `network_unavailable` | DNS、连接、TLS 或网络不可达 | 是，有限次数 | 重试后换备用源 |
| `source_timeout` | 请求或总体预算超时 | 是，有限次数 | 重试后换备用源 |
| `adapter_unavailable` | 脚本、可执行文件或运行依赖缺失 | 否 | 按部署故障处理 |
| `adapter_execution_error` | collector 进程异常退出或未捕获异常 | 仅瞬时故障可重试 | 确定性错误按部署故障处理 |
| `adapter_output_contract_error` | collector 未产出约定文件、退出结构或 schema | 否 | 修正 adapter，必要时换源 |
| `http_4xx` | 参数、权限、Referer 或凭证问题 | 通常否 | 修正配置或换备用源 |
| `http_5xx` | 源站内部错误 | 是，有限次数 | 重试后换备用源 |
| `rate_limited` | 429 或显式限流 | 是，遵守等待时间 | 换备用源或阻塞 |
| `empty_response` | 0 字节或无非空数据 | 最多一次 | 换备用源 |
| `html_error_page` | 200 但内容不是约定数据 | 否或最多一次 | 换备用源 |
| `content_decode_error` | 编码/压缩/解析失败 | 最多一次 | 换备用源 |
| `response_schema_changed` | envelope、字段或类型漂移 | 否 | 升级 adapter，必要时阻塞 |
| `incomplete_batch` | 部分请求 symbol 缺失 | 是，仅补缺项 | 仍不完整则阻塞 |
| `invalid_observation_time` | 时间缺失、未来时间或时区非法 | 否 | 换源或阻塞 |
| `stale_data` | 超出 freshness policy | 是 | 换源；仍过期则阻塞 |
| `crosscheck_missing` | 必需交叉验证缺失 | 可补取 | 补取失败则阻塞 |
| `source_conflict` | 两个有效来源数值冲突 | 否 | 直接阻塞，人工调查 |
| `snapshot_integrity_error` | 文件缺失或哈希不符 | 否 | 阻塞并告警 |

错误码是稳定 API/数据库契约，不得用异常字符串代替。

“数据源失败”和“采集程序失败”必须区分：

- DNS、连接、超时、429、5xx、源站空响应或 schema 漂移属于数据源故障，按 2.7.5 重试/换源。
- 缺依赖、未安装可执行文件、collector import 错误、确定性代码异常或输出契约不成立属于系统故障，默认标记 `failed`，不能长期用备用源掩盖。
- `source_timeout` 导致的子进程被杀，或明确的临时 OS/进程故障，可以有限重试；如果仍失败且备用 adapter 健康，可按显式 `fallback_on_adapter_error` 策略换源，并在 `collection_result.warnings` 中记录 `primary_adapter_failed`。
- 连续多个 run 出现同一 adapter 系统故障时，adapter 进入 `degraded` 健康状态并告警；人工修复后必须通过 fixture 回归测试才能恢复 primary。

#### 2.7.5 重试与换源决策树

首版使用以下确定性流程：

```text
读取 required facts 和 freshness/crosscheck/fallback policy
  -> 如果已有未过期且可复用事实：使用并记录复用原因
  -> 否则调用主 adapter
      -> 可重试错误：同一 adapter 有限重试
      -> 不可重试错误或重试耗尽：尝试已批准的备用 adapter
  -> 任一有效响应通过响应/字段/时间/语义校验
  -> 执行必需的交叉核验
      -> 通过：提交 fact 和 collection_result
      -> 缺失或冲突：blocked
  -> 所有来源失败或不可用：blocked
```

默认运行参数：

```text
per_request_timeout_seconds: 20
max_attempts_per_source: 2
retry_backoff_seconds: [0.5, 1.5]
max_total_collection_seconds: 180
max_sources_per_required_metric: 2
```

参数必须来自配置并在 run manifest 中记录 `collection_config_sha256`。不能无限重试，不能对所有 4xx 反复尝试，不能在主源返回有效但冲突的数据后自行挑选一个数值。

遇到 429 时必须优先遵守 `Retry-After`，且等待时间计入 `max_total_collection_seconds`；没有该 header 时使用配置退避。瞬时可重试错误使用固定上限的指数退避。

为防止坏源拖垮日常任务，允许使用简单熔断：

- 同一 adapter 连续 3 次出现可重试的数据源故障后，进入 `degraded`，冷却 10 分钟。
- 冷却期内的 run 可以在 attempt 中记录 `skipped_degraded_adapter`，直接使用已批准备用源。
- 冷却结束后只发一个探测请求；成功则恢复 `healthy`，失败则重新进入冷却。
- 熔断只适用于数据源/临时执行故障，不适用于确定性代码错误、事实冲突或快照损坏。
- 熔断状态不能改变 required facts 和交叉核验要求；备用源不足时仍然阻塞。

备用源只有满足下列全部条件才算有效：

1. metric 单位、期间、复权/报告期/币种和 origin 口径一致。
2. 来源本身通过同一时效与字段校验。
3. 达到该 metric 的 `crosscheck_policy`。
4. 没有覆盖或改写历史 fact。

如果某个必需 metric 本来要求双源交叉验证，主源失效后只拿到一个备用源，仍然阻塞；换源不能绕开双源要求。

#### 2.7.6 解析失败后的处置

parser 失败分为“可由同源重试解决”和“可由换源解决”两类：

- 网络截断、瞬时非 JSON 响应：允许有限重试。
- collector 进程被超时终止或明确可重试的临时执行错误：允许有限重试；确定性代码/部署错误不重试。
- 字段缺失、类型变化、字段位置变化、HTML 错误页稳定复现：标记 `response_schema_changed` 或 `html_error_page`，不反复抓同一 URL。
- 批量响应只有部分记录：只补抓缺失 symbol，不允许用上一轮记录补齐。
- 任一必需记录字段非法：整个必需 batch 不得提交 fact。
- 可选记录失败：可继续，但必须进入 `warnings` 和 `collection_result.omissions`，且其下游模型/章节不得声称使用了完整数据。
- 解析器无法判断口径：按阻塞处理，不从候选字段中猜测。

#### 2.7.7 阻塞结果与任务状态

`valuation_run.status` 使用稳定状态：

```text
initialized
collecting
normalizing
building_packet
running_models
awaiting_llm
awaiting_review
published
blocked
failed
cancelled
```

含义：

- `blocked`：外部事实无法取得、过期、冲突或解析不符合契约；系统本身运行正常。
- `failed`：程序、数据库、文件系统或内部一致性错误。
- `cancelled`：用户主动取消。
- `partial`：只用于批处理刷新，不用于单标的估值 run。

阻塞时必须持久化：

```json
{
  "status": "blocked",
  "stage": "normalizing",
  "error_code": "source_conflict",
  "retryable": false,
  "instrument_id": 1,
  "market": "A",
  "metric_codes": ["roe_normalized"],
  "period": "2025-12-31",
  "attempt_ids": ["attempt_01", "attempt_02"],
  "snapshot_ids": ["snap_01", "snap_02"],
  "expected_sources": ["primary", "secondary"],
  "message": "两个已验证来源的 ROE 差异超过允许阈值"
}
```

该结果通过 `collection_result.json` 和 `run_manifest.json` 保存，同时映射到 `valuation_runs`、`job_runs` 和 Web 状态。候选报告、`AiRun`、排名和 publication bundle 均不得生成；如果 LLM 尚未调用，不得创建“成功但为空”的 AI 记录。

上一版已发布报告、排名和历史 bundle 保持不变。Web 应明确显示“本次更新受阻”以及阻塞字段，不能把旧卡伪装成刚更新成功。

任务状态映射：

| 内部结果 | `job_runs.status` | `job_runs.phase` | `ai_runs` |
|---|---|---|---|
| collection/normalize/packet 阻塞 | `blocked` | `blocked` | 不创建 |
| LLM 任务 evidence 阻塞 | `blocked` | `awaiting_llm` | `blocked` |
| 程序/模型/文件/数据库故障 | `failed` | 对应阶段 | 已创建则 `failed` |
| 全市场部分刷新 | `partial` | `completed` | 不适用 |
| 成功候选 | `succeeded` | `awaiting_review` | `succeeded` |

`job_runs` 和 `ai_runs` 都需要兼容增加 nullable `error_code` 和结构化 `error_json`。Web 面向用户显示：

1. 一句人话：例如“本次未能取得最新股价，已保留上一版估值”。
2. 影响范围：哪个市场、哪个指标、是否影响排名。
3. 可选动作：稍后重试、检查数据源、查看技术详情。
4. 技术详情：error code、attempt 链、来源和时间；默认折叠。

不得把 Python traceback、原始 URL 凭证或整段 stderr 直接展示给普通用户。

#### 2.7.8 恢复与重跑

- 同一 run 内只允许对可重试的 transient attempt 立即重试。
- 一旦 run 进入 `blocked`，其 attempt、错误和已捕获快照不可原地修改。
- 数据源恢复后重新发起新 run，并保留被阻塞 run 作为审计记录。
- 可由人工修正配置或 adapter 后重跑；不得直接编辑旧快照、旧 fact 或旧错误。
- 恢复流程必须重新执行时效检查；不能在数小时后继续使用恢复前的临时有效响应。

#### 2.7.9 数据库与文件系统一致性

内容快照和运行时数据按以下顺序提交：

1. 将响应写入 run staging 临时文件。
2. 计算 SHA-256 并原子重命名到内容寻址路径。
3. 校验落盘文件存在且哈希一致。
4. 在数据库事务中写 `source_snapshot`、attempt 和 fact。
5. 事务失败时保留可用于诊断的孤儿文件，但不得留下引用该文件的 fact；后续由受控 GC 清理。

读取 fact 前必须能验证快照文件和哈希。数据库有记录但文件缺失时返回 `snapshot_integrity_error`，禁止只凭数据库中的解析值继续。

所有 collector 必须配置并记录：

```text
max_response_bytes            单次原始响应上限
max_decompressed_bytes        解压后内容上限
max_total_run_snapshot_bytes  单次 run 合计快照上限
snapshot_snippet_bytes        超限时允许保留的诊断片段上限
snapshot_retention_days       原始快照保留期
```

检查必须在流式读取响应时执行，不能先完整读入内存再检查。超过上限时记录 `response_too_large`，停止解析并进入换源或阻塞；不得截断后当成有效快照继续使用。无效诊断片段不是完整快照，不能作为 fact 证据。

快照保留期到期后，已发布 bundle 引用的快照默认必须保留；未被任何已发布 run 引用且超过保留期的孤儿响应才可清理。GC 不得删除仍在审计期内的失败 run 证据。

`available_at` 必须由 provider adapter 显式推导并记录依据：

- 源站给出正式发布时间或通知日期时，以该时间为准。
- 只有数据日期、没有发布时间时，不得声称拥有精确 historical availability；默认使用首次成功抓取时间，并标记 `available_at_basis=fetched_at`。
- 无法可靠推导时允许当前估值使用，但不得用于严格 point-in-time 回测，必须标记 `backtest_eligible=false`。

#### 2.7.10 排名重算与部分刷新

全市场行情刷新允许把成功报价入库，但“部分刷新成功”不等于“可以发布新排名”。

排名重算必须满足：

1. 参与排名的每个标的有满足 freshness policy 的报价；不能静默取数据库中的旧报价补位。
2. 必需宏观数据未过期；不能使用默认利率或旧缓存替代。
3. 行情、宏观和估值事实的 `as_of` 口径可解释。
4. 部分刷新造成的缺口会在 `coverage` 中明确列出。

如果覆盖不完整：

- 可以保存已成功 `QuoteObservation`。
- `job_runs.status=partial`，并记录缺失的 symbol/market。
- 默认保留上一版完整 `ranking_runs`，不发布混合新旧价格的新排名。
- Web 必须显示排名数据日期和“行情部分更新”状态。

只有 `ranking_coverage_policy` 明确允许“缺失标的不参与排名”时，才可生成标注为不完整的新排名；不得把该模式作为默认行为。

---

## 3. 目标模块结构

建议新增或拆分以下模块。不要一次性移动所有旧代码，先新增边界，再逐步迁移调用方。

```text
apps/api/app/
  data/
    __init__.py
    artifacts.py              # 不可变文件写入、哈希、路径解析
    attempts.py               # 请求/重试/换源 attempt 登记
    collection.py             # required facts 获取编排与 collection_result
    errors.py                 # 稳定错误码和结构化阻塞异常
    policies.py               # freshness/crosscheck/fallback 配置
    collectors/
      __init__.py
      base.py                 # 统一超时、重试、换源、内容校验协议
      quotes.py               # 复用现有腾讯行情 provider
      financials.py           # 东方财富等财务报表
      dividends.py
      valuation_history.py
      macro.py
      index_weights.py
      etf_nav.py
    normalizers/
      __init__.py
      financials.py           # 年报、中报、季报、TTM、累计数口径
      quotes.py
      macro.py
      index_weights.py
    packet/
      __init__.py
      builder.py              # 生成 valuation_packet
      requirements.py         # 不同路径需要哪些事实
      quality.py              # 新鲜度、缺失、冲突、交叉核验
  valuation/
    __init__.py
    registry.py               # 模型注册表
    engine.py                 # 执行模型并生成 trace
    assumptions.py
    classification.py
    card_builder.py
    replay.py
    models/
      __init__.py
      quality.py
      stable.py
      cyclical.py
      financial.py
      etf.py
      cross_market.py
      outcomes.py             # 安全边际、收益、回撤、仓位
  llm/
    contracts.py
    prompts.py
    context.py                # 构建 L0-L3 分层上下文
    change_detector.py        # 对比上一 bundle，生成 change_set
    section_cache.py          # 判断和叙述的章节级复用
    judgment.py               # 生成并校验 llm_judgment
    narrative.py              # 只更新受影响叙述章节
    usage.py                  # token、缓存和调用成本记录
  ask_codex/
    contracts.py              # 预留：解释请求、回答块和上下文引用
    service.py                # 预留：按标的/run 构建只读解释上下文
    store.py                  # 预留：对话与消息独立持久化
    executor.py               # 预留：调用 valuation-explain skill
  schemas/
    source_snapshot_v1.json
    source_fetch_attempt_v1.json
    collection_result_v1.json
    metric_collection_policy_v1.json
    fact_observation_v1.json
    run_manifest_v1.json
    validation_report_v1.json
    valuation_packet_v1.json
    valuation_packet_summary_v1.json
    change_set_v1.json
    context_manifest_v1.json
    llm_judgment_v1.json
    llm_judgment_patch_v1.json
    llm_task_blocked_v1.json
    llm_task_result_v1.json
    model_result_v1.json
    calculation_trace_v1.json
    publication_bundle_v1.json
```

后续 UI 预留：

```text
apps/web/src/components/AskCodexPanel.vue
apps/web/src/components/AskCodexMessage.vue
apps/web/src/lib/ask-codex.ts
```

后续独立 Skill 预留：

```text
.codex/skills/valuation-explain/
  SKILL.md
  references/
    explanation-patterns.md   # 方法、数据、合理性、敏感性解释模板
    evidence-query.md         # 只读查询和引用规则
    explanation-v1.schema.json
```

`ask_codex` 不进入估值计算依赖。删除、故障或关闭该功能不能影响估值、排名、复核和历史卡读取。

短期保留：

- `apps/api/app/providers/tencent.py`
- `apps/api/app/services/revaluation.py`
- `apps/api/app/services/importer.py`
- `apps/api/app/services/card_contract.py`

采用 adapter 包装旧实现，避免大范围移动导致回归。

---

## 4. 数据契约

### 4.1 `source_fetch_attempt`、`source_snapshot` 和 `collection_result`

#### 4.1.1 `source_fetch_attempt`

每次网络或文件抓取尝试都保存一条不可变记录，包括重试、换源和失败。

```json
{
  "schema_version": "1.0",
  "attempt_id": "attempt_01...",
  "run_id": "run_01...",
  "instrument_id": 1,
  "metric_group": "quote",
  "market": "A",
  "provider": "tencent",
  "adapter_id": "tencent.quote",
  "adapter_version": "1.0.0",
  "request": {
    "url": "https://...",
    "method": "GET",
    "params": {},
    "headers_safe": {}
  },
  "request_fingerprint": "sha256:...",
  "attempt_number": 1,
  "started_at": "2026-11-14T10:12:31+08:00",
  "finished_at": "2026-11-14T10:12:32+08:00",
  "http_status": 503,
  "outcome": "failed",
  "error_code": "http_5xx",
  "error_message": "upstream unavailable",
  "retryable": true,
  "snapshot_id": "snap_01..."
}
```

`outcome` 只允许：`accepted`、`invalid_content`、`transport_error`、`blocked`。

预检失败、DNS/连接失败或超时时可以没有 `snapshot_id`。这个字段为空不能被解释为“返回了空数据”。

#### 4.1.2 `source_snapshot`

只要捕获到响应字节，就保存不可变快照，包括无效 JSON、HTML 错误页和源站变更后的新格式。

```json
{
  "schema_version": "1.0",
  "snapshot_id": "snap_01...",
  "provider": "eastmoney",
  "adapter_id": "eastmoney.financials",
  "adapter_version": "1.0.0",
  "retrieved_at": "2026-11-14T10:12:31+08:00",
  "content_type": "application/json",
  "content_encoding": "utf-8",
  "content_bytes": 48231,
  "content_sha256": "...",
  "storage_path": "storage/source_snapshots/ab/cd/...",
  "validation_passed": true,
  "validation_errors": [],
  "observed_at": "2026-09-30",
  "available_at": "2026-10-28",
  "parser_version": "eastmoney.financials.1.0.0"
}
```

要求：

- 原始响应按内容哈希存盘；相同内容可复用文件，但每次抓取仍通过 attempt 保留时间与重试链。
- URL、params 和安全 headers 存在 attempt 中，token、cookie 和账号凭证必须脱敏。
- `retrieved_at` 表示何时抓取。
- `observed_at` 表示数据本身对应的时间。
- `available_at` 表示该数据在分析世界中最早可用的时间，用于防止未来函数。
- PDF、XLS、HTML、JSON 都允许保存，保存时必须记录 MIME 类型、字节数和哈希。
- `validation_passed=false` 的快照只用于诊断和 parser 回归，不得被 fact 引用。
- 无法解析出 `observed_at`/`available_at` 的无效快照可将对应字段设为空，但这类快照永远不能进入 fact。
- 已写入的快照内容不可修改；新响应必须生成新 hash/新快照。

#### 4.1.3 `collection_result`

`collection_result` 是数据准备阶段的汇总账本，也是判断能否继续估值的唯一入口。

```json
{
  "schema_version": "1.0",
  "run_id": "run_01...",
  "status": "accepted",
  "as_of": "2026-11-14",
  "required_metric_codes": ["quote.price_a", "roe_normalized"],
  "reusable_fact_ids": ["fact:quote_a_2026_11_14"],
  "accepted_fact_ids": ["fact:quote_a_2026_11_14", "fact:roe_2025"],
  "attempt_ids": ["attempt_01...", "attempt_02..."],
  "snapshot_ids": ["snap_01...", "snap_02..."],
  "used_fallbacks": [
    {
      "metric_code": "quote.price_a",
      "primary": "tencent",
      "used": "sina",
      "reason": "source_timeout"
    }
  ],
  "crosschecks": [],
  "warnings": [],
  "omissions": [],
  "blocking_errors": [],
  "collection_config_sha256": "...",
  "metric_collection_policy_sha256": "...",
  "collection_result_sha256": "..."
}
```

`status` 只允许 `accepted` 或 `blocked`。`accepted` 可以带 optional omissions；`blocked` 必须包含至少一个结构化 `blocking_errors`，且不能进入 packet builder。

#### 4.1.4 `metric_collection_policy`

每个必需 metric 的获取策略必须显式配置，并由 policy 文件 hash 进入 run manifest。

```json
{
  "schema_version": "1.0",
  "metric_group": "quote",
  "metric_codes": ["quote.price_a", "quote.pe_a", "quote.pb_a"],
  "required_for_paths": ["financial"],
  "required": true,
  "freshness": {
    "current_run_required": true,
    "max_age_seconds": null,
    "period_rule": "latest_available",
    "available_at_basis": "fetched_at"
  },
  "sources": {
    "primary": ["tencent.quote"],
    "fallback": ["configured.approved_quote_backup"],
    "fallback_on_adapter_error": false
  },
  "retry": {
    "max_attempts_per_source": 2,
    "backoff_seconds": [0.5, 1.5]
  },
  "crosscheck": {
    "min_independent_sources": 2,
    "max_relative_diff_pct": 1.0,
    "conflict_action": "block"
  },
  "batch_atomicity": "all_required_symbols",
  "limits": {
    "max_response_bytes": 65536,
    "max_decompressed_bytes": 65536,
    "max_total_run_snapshot_bytes": 2097152,
    "snapshot_snippet_bytes": 8192,
    "snapshot_retention_days": 365
  }
}
```

要求：

- `fallback` 只允许引用注册表内、语义口径相同的 adapter。
- `conflict_action` 首版只允许 `block`。
- `current_run_required=true` 的行情不能从历史 `QuoteObservation` 复用。
- policy 修改后必须生成新 hash，旧 run 继续引用旧 policy。
- 所有体积上限必须为正整数，且 `max_decompressed_bytes` 不能突破 adapter 自身的硬上限。
- 快照被已发布 bundle 引用时不得仅因保留期到期而删除。

### 4.2 `fact_observation`

把原始响应解析成统一事实。一个事实只表达“某标的、某指标、某期间、某口径下的一个值”。

```json
{
  "fact_id": "fact_01...",
  "instrument_id": 1,
  "metric_code": "net_profit_parent",
  "period_start": "2026-01-01",
  "period_end": "2026-09-30",
  "period_type": "ytd",
  "frequency": "quarterly",
  "basis": "consolidated",
  "currency": "CNY",
  "unit": "CNY",
  "value": 123456789.0,
  "observed_at": "2026-09-30",
  "available_at": "2026-10-28",
  "source_snapshot_id": "snap_01...",
  "source_attempt_id": "attempt_01...",
  "source_locator": "Data[0].PARENT_NETPROFIT",
  "parser_version": "eastmoney.financials.1.0.0",
  "quality_status": "verified",
  "crosscheck_fact_ids": [],
  "revision_of": null
}
```

必须区分：

- `annual` / `ytd` / `quarter_single` / `ttm`
- `consolidated` / `parent_only`
- `reported` / `restated`
- 实际值 / 估算值 / 判断值

真实财务值不得在 `fact_observation` 中保存成估算值。LLM 假设应进入 `llm_judgment`。

`quality_status` 至少区分：

- `unverified`：仅用于导入过程中的临时状态，不能进入 packet。
- `single_source`：只来自一个来源，只可用于策略明确允许单源的指标。
- `verified`：通过字段、时效和语义校验。
- `crosschecked`：达到该 metric 的跨源核验要求。
- `conflicted`：有效来源之间存在冲突，不得被任何下游使用。

`observed_at` 是数据时点，`available_at` 是最早可知时点，`source_snapshot_id` 指向不可变内容，`source_attempt_id` 指向取得该内容的请求。四者缺一不可。

### 4.3 `derived_metric`

衍生指标由版本化公式计算。

```json
{
  "metric_id": "metric_01...",
  "metric_code": "eps_ttm",
  "value": 5.79,
  "unit": "CNY/share",
  "as_of": "2026-09-30",
  "formula_id": "eps_ttm.v1",
  "input_refs": [
    "fact:eps_fy_2025",
    "fact:eps_ytd_2025_h1",
    "fact:eps_ytd_2026_h1"
  ],
  "parameters": {},
  "formula_version": "1.0.0",
  "output_hash": "..."
}
```

### 4.4 `valuation_packet`

它是数据处理完成后的冻结结果，也是 LLM 唯一需要读取的数据入口。

最小结构：

```json
{
  "schema_version": "1.0",
  "run_id": "run_01...",
  "instrument": {
    "id": 1,
    "name": "招商银行",
    "asset_type": "stock"
  },
  "as_of": "2026-11-14",
  "analysis_date": "2026-11-14",
  "timezone": "Asia/Shanghai",
  "codes": {
    "A": "600036.SH",
    "H": "03968.HK"
  },
  "facts": [],
  "derived_metrics": [],
  "source_snapshots": [],
  "path_candidates": [
    {
      "path": "financial",
      "score": 95,
      "reasons": ["行业为银行"],
      "evidence_refs": ["fact:..."]
    }
  ],
  "model_inputs": {},
  "data_quality": {
    "status": "complete",
    "missing": [],
    "warnings": [],
    "crosscheck_failures": []
  },
  "collection_result_sha256": "...",
  "packet_sha256": "..."
}
```

要求：

- packet 生成后不可原地修改；修订必须生成新 run。
- packet 中所有数值必须引用 `fact_id`、`metric_id`，或明确标为 `assumption_required`。
- LLM prompt 只引用 packet 路径和哈希，不复制可变化的大量原始数据到 prompt。
- packet 必须包含来源摘要，但来源摘要不能替代原始快照。
- 只有 `collection_result.status=accepted` 时才允许构建 packet。
- `data_quality.status` 只允许 `complete` 或 `complete_with_optional_warnings`；阻塞结果不得生成 packet。

### 4.5 `valuation_packet_summary`

完整 packet 供脚本和审计使用，LLM 默认只读取压缩摘要。摘要必须来自 packet，不能由 LLM 自行总结生成。

```json
{
  "schema_version": "1.0",
  "packet_sha256": "...",
  "instrument": {
    "name": "招商银行",
    "asset_type": "stock",
    "codes": {"A": "600036.SH", "H": "03968.HK"}
  },
  "as_of": "2026-11-14",
  "data_quality": {
    "status": "complete",
    "warnings": []
  },
  "path_candidates": [
    {"path": "financial", "score": 95, "reason": "银行行业"}
  ],
  "key_metrics": [
    {
      "metric_id": "metric:roe_normalized",
      "value": 13.0,
      "unit": "%",
      "as_of": "2026-09-30"
    }
  ],
  "evidence_index": [
    {
      "ref": "fact:annual_report_audit_opinion",
      "label": "2025 年标准无保留意见",
      "source_id": "snap:..."
    }
  ],
  "changed_since_previous": []
}
```

摘要要求：

- 只保留支持路径分类、质量判断和假设选择的关键事实。
- 长历史序列只保留期数、端点、分位和 `metric_id`，不全部展开。
- 来源只保留 ID、日期和短标签。
- LLM 可以看到“存在什么证据”，但不默认看到全部证据正文。
- 摘要大小受 `judgment_context_max_tokens` 控制。

### 4.6 `change_set`

`change_set.json` 是增量更新的主输入，记录本次和上一个 bundle 的差异。

```json
{
  "schema_version": "1.0",
  "phase": "pre_model",
  "base_bundle_sha256": "...",
  "current_packet_sha256": "...",
  "changes": [
    {
      "change_type": "price_changed",
      "node_refs": ["fact:quote_a_2026_11_14"],
      "affected_metrics": ["safety_margin"],
      "affected_models": ["outcomes"],
      "affected_sections": ["dashboard-a", "valuation-a"],
      "materiality": "low",
      "requires_judgment_llm": false,
      "requires_narrative_refresh": null
    }
  ],
  "affected_sections": ["dashboard-a", "valuation-a"],
  "requires_judgment_llm": false,
  "requires_narrative_refresh": null
}
```

`phase` 只允许：

- `pre_model`：模型最终执行前生成，包含 `requires_judgment_llm`，`requires_narrative_refresh` 必须为 `null`。
- `final`：模型执行后生成，两个字段均为布尔值，并引用相同的 `current_packet_sha256`。

`pre_model` 和 `final` 都是不可变文件；后者不能原地修改前者。LLM 上下文只引用 `pre_model` 及其 hash，发布 bundle 同时保存 `change_set.pre_model.json` 和 `change_set.json`。

两个标志分别控制不同阶段：

- `requires_judgment_llm`：是否需要 LLM 更新路径、假设或质量判断，必须在模型最终执行前确定。
- `requires_narrative_refresh`：模型结果产生后，结论是否跨档、风险逻辑是否变化，是否需要更新叙述章节。

以下变化默认为 `requires_judgment_llm=false`：

- 仅现价、汇率、无风险利率变化。
- 仅排名权重变化。
- 仅展示格式变化。
- 仅模型输出数值变化，但结论和逻辑阈值未跨档。

以下变化通常需要 judgment LLM：

- 新财报或财务重述。
- 审计意见、监管指标、行业供需证据发生实质变化。
- 路径分类变化或关键假设被人工覆盖。
- 结论跨档，例如从“合理”变为“高估”。
- 风险逻辑被触发或解除。

`requires_narrative_refresh` 只能由 post-model `change_detector` 写入；不能在模型尚未运行时猜测结论是否跨档。

### 4.7 `context_manifest`

每次 LLM 调用都必须生成上下文清单，记录实际提供了什么，避免重复灌入无关内容。

```json
{
  "schema_version": "1.0",
  "skill_name": "valuation-judgment",
  "skill_version": "1.0.0",
  "skill_sha256": "...",
  "prompt_version": "judgment.1.0.0",
  "base_instruction_sha256": "...",
  "model_registry_sha256": "...",
  "packet_summary_sha256": "...",
  "change_set_sha256": "...",
  "previous_judgment_sha256": "...",
  "selected_evidence_refs": ["fact:...", "metric:..."],
  "allowed_tools_sha256": "...",
  "tool_trace_sha256": "...",
  "estimated_input_tokens": 6120,
  "max_input_tokens": 8000,
  "cache_prefix_sha256": "..."
}
```

Prompt 布局：

```text
[稳定前缀]
system rules
output schema
model registry summary

[低频上下文]
previous approved judgment
unchanged section summaries

[本次增量]
packet summary / change_set
affected evidence excerpts
```

稳定前缀必须和易变化的增量分开，避免同一条规则在每次更新中以不同文字重复出现。

Ask Codex 使用同一 manifest 结构时，`skill_name` 必须为 `valuation-explain`，并记录 skill 文件 hash、允许工具和实际工具调用记录。不同 skill 的上下文不能混用。

### 4.8 `llm_judgment`

LLM 第一阶段只输出判断和假设。

```json
{
  "schema_version": "1.0",
  "packet_sha256": "...",
  "path_decision": {
    "path": "financial",
    "reason": "银行业适用 PB-ROE",
    "evidence_refs": ["fact:..."]
  },
  "quality_judgment": {
    "rating": 3,
    "score": 86,
    "moat": "中高",
    "gate_pass": true,
    "dimensions": [
      {
        "key": "moat",
        "score": 8,
        "assessment": "零售客户基础和低成本存款形成护城河",
        "evidence_refs": ["fact:...", "snapshot:..."]
      }
    ]
  },
  "assumptions": [
    {
      "key": "long_term_growth",
      "value": 3.0,
      "unit": "%",
      "reason": "结合历史增长和行业增速下调",
      "evidence_refs": ["metric:..."]
    }
  ],
  "model_selection": [
    {
      "model_id": "pb_roe",
      "reason": "银行核心估值方法"
    }
  ],
  "warnings": []
}
```

允许 LLM 输出：

- 路径选择
- 质地定性评价
- 护城河判断
- 审计意见解释
- 周期特征解释
- 核心假设及其证据
- 从注册表中选择模型
- 风险叙述
- 最终投资逻辑的自然语言草稿

禁止 LLM 输出：

- 原始财务值
- TTM、CAGR、ROE、历史分位
- 估值倍数和合理价格
- 安全边际和收益拆解
- 仓位比例算术
- 排名分数

### 4.8.1 `llm_task_blocked`

当 packet 本身已 accepted，但 LLM 在受控 evidence 查询中发现引用缺失、哈希不符、内容与摘要冲突，或任务要求的信息不在允许上下文中时，只能返回阻塞结果。

```json
{
  "schema_version": "1.0",
  "task_type": "judgment",
  "packet_sha256": "...",
  "context_manifest_sha256": "...",
  "status": "blocked",
  "error_code": "evidence_reference_unresolved",
  "message": "所需风险证据在此 run 中不存在",
  "requested_refs": ["fact:..."],
  "attempted_queries": [
    {
      "command": "evidence fact",
      "ref": "fact:...",
      "error_code": "not_found"
    }
  ]
}
```

该结果不包含估值结论、假设默认值或补写叙述。collector/parser/packet 失败不能进入 LLM 任务，因此不能使用本 schema 掩盖前置数据失败。

#### 4.8.2 `llm_task_result` envelope

Codex 执行输出统一包在最小 envelope 中：

```json
{
  "schema_version": "1.0",
  "status": "completed",
  "payload": {}
}
```

- `completed` 的 payload 由服务端按首次分析校验为 `llm_judgment_v1`，或按增量分析校验为 `llm_judgment_patch_v1`。
- `blocked` 的 payload 必须符合 `llm_task_blocked_v1`。
- envelope 本身不能携带事实更新、模型数值或任意工具结果。
- Codex 运行必须使用 `sandbox_workspace_write.network_access=false`，且服务端不得执行联网预检来代替无网络沙箱。

### 4.9 `llm_judgment_patch` 和章节缓存

更新时优先要求 LLM 输出 patch，而不是新 judgment 全文。

```json
{
  "schema_version": "1.0",
  "base_judgment_sha256": "...",
  "packet_sha256": "...",
  "operations": [
    {
      "op": "replace",
      "path": "/assumptions/0/value",
      "value": 2.5,
      "reason": "新季报显示收入增速下降",
      "evidence_refs": ["fact:..."]
    }
  ],
  "unchanged_sections": ["quality", "cycle"],
  "requires_full_rewrite": false
}
```

章节缓存至少保存：

```text
section_key
content_json
input_refs
input_hashes
model_versions
text_sha256
created_from_run_id
```

失效规则：

- 章节引用的 fact/metric/assumption/model 发生变化时失效。
- 仅价格变化且章节不含价格时保留。
- 仅数字模板替换能完成时，不调用 LLM。
- 结论是否跨档由规则判断；跨档时才要求 LLM 更新 `conclusion` 和相关风险章节。

### 4.10 `model_result` 和 `calculation_trace`

每个模型输出一个版本化结果和完整 trace。

```json
{
  "schema_version": "1.0",
  "run_id": "run_01...",
  "model_id": "pb_roe",
  "model_version": "1.0.0",
  "input_hash": "...",
  "parameters": {
    "long_term_growth": 3.0
  },
  "outputs": {
    "fair_pb": 1.04,
    "fair_price_cny": 47.2
  },
  "nodes": [
    {
      "node_id": "pb_roe.fair_pb",
      "kind": "formula",
      "formula_id": "pb_roe.v1",
      "inputs": {
        "roe": "metric:roe_normalized",
        "g": "assumption:long_term_growth",
        "r": "metric:required_return"
      },
      "output": 1.04,
      "output_hash": "..."
    }
  ]
}
```

禁止把 trace 只写成自由文本。至少要有稳定节点 ID、输入引用、参数、输出和哈希。

### 4.11 `publication_bundle`

成功候选发布时冻结：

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
llm_judgment.json
model_results.json
calculation_trace.json
card.json
validation_report.json
bundle_sha256
```

`ValuationReport` 通过 `valuation_run_id` 关联 bundle，不再只依赖 `raw_card`。

`source_snapshot_manifest.json` 必须逐项记录相对路径、字节数、SHA-256 和验证状态。`source_attempts.json` 记录该 run 涉及的所有请求、重试、换源和拒绝原因。

`bundle_sha256` 的计算规则必须冻结：

1. bundle 内 JSON 使用 UTF-8、`sort_keys=true`、紧凑分隔符和单个结尾换行。
2. manifest 对每个文件记录规范化相对路径和文件 SHA-256。
3. bundle hash 是 manifest 规范化 bytes 的 SHA-256，不包含 `bundle_sha256` 自身。
4. 审批和 replay 都必须先重算全部文件 hash，再校验 bundle hash。
5. 路径必须位于 bundle 根目录内，禁止 `..`、绝对路径和符号链接逃逸。

发布顺序：

```text
写满 staging run 目录
-> 写逐文件 manifest
-> 原子重命名到正式 run 目录
-> 数据库事务写 valuation_run/report
-> 失败则数据库回滚，正式目录标记 orphan 等待 GC
```

`blocked` 和 `failed` run 只生成 `run_manifest.json`、`collection_result.json`、attempts、已捕获快照和 `validation_report.json`，不生成 `publication_bundle.json`、候选卡或排名。

### 4.12 `ask_codex_conversation`

“问 Codex”是面向普通用户的结果解释窗口，不参与估值计算、发布和排名。它预留为后续独立能力，不阻塞 WP0–WP6 的 MVP。

用户可以从某个结果、公式、假设或证据入口打开解释窗口，例如：

- “这个合理中枢为什么是 47.2 元？”
- “为什么长期增长率取 3%？”
- “PB-ROE 这次为什么得出低估？”
- “这个风险结论依据了哪些事实？”

这类问题有两个特点：

1. 用户问题开放，无法穷举成固定的前端说明块。
2. 回答必须现场选择模型节点、证据和口径，并判断这些输入是否合理，属于自然语言追溯，不是静态展示。

因此 Ask Codex 必须由独立解释 skill 驱动，前端只负责选择上下文、展示回答和跳转到证据。

#### 4.12.1 独立 `valuation-explain` skill

建议新增项目级 skill：

```text
.codex/skills/valuation-explain/
  SKILL.md
  references/
    explanation-patterns.md
    evidence-query.md
    explanation-v1.schema.json
```

触发场景：

- 解释某个估值结果为什么得到该数值。
- 解释某个估值方法的适用性、公式和限制。
- 解释某个数据值的来源、日期、口径和交叉核验状态。
- 质疑某个假设是否合理，或判断输入变化对结果的影响。
- 比较当前 run 内不同市场、方法或情景的差异。

该 skill 与 `value-investing` 分离：

| 能力 | `value-investing` | `valuation-explain` |
|---|---|---|
| 目标 | 首次分析并生成估值 | 解释已发布估值 |
| 数据 | 通过 collector/packet 获取 | 只读当前 run 的事实和证据 |
| 计算 | 调用确定性模型 | 引用既有 trace；what-if 只调用模型工具 |
| 输出 | card / judgment / model input | explanation |
| 权限 | 估值生产链 | 只读，不能发布或修改 |
| 网络 | 由 collector 获取 | 禁止 |

不要通过复用 `value-investing` 并附加几句解释要求来实现该窗口。两者混用会让 Codex 倾向重新取数、重选方法或自行算数，破坏“解释当前 run”的边界。

#### 4.12.2 解释模式

Codex 可以把自然语言问题归入一个或多个模式，但所有模式都受同一证据约束。

| 模式 | 用户问题示例 | 必须展开的内容 |
|---|---|---|
| `result_trace` | “为什么合理中枢是 47.2 元？” | 输出值 -> 公式节点 -> metric -> fact/snapshot |
| `method_rationale` | “为什么用 PB-ROE？” | 方法适用条件、备选方法、当前路径原因、方法局限 |
| `data_quality` | “这个 ROE 可靠吗？” | 来源、日期、口径、已用备用源、交叉核验、时效 |
| `assumption_review` | “3% 永续增长合理吗？” | 假设依据、允许范围、历史参照、敏感性和反证 |
| `reasonableness` | “这组输入推出来的估值合理吗？” | 内部一致性、区间位置、历史/同业参照、敏感度、异常项 |
| `what_if` | “如果增长率降到 2% 会怎样？” | 通过模型引擎生成 counterfactual result，不由 LLM 手算 |

`what_if` 只能调用版本化模型工具生成数字。解释 skill 不得直接用自然语言推导新的 fair price、安全边际或收益。

#### 4.12.3 输入上下文

每个问题生成独立、不可变的解释上下文：

```text
explain_request.json
run_manifest.json
valuation_packet_summary.json
selected_model_result.json
selected_calculation_trace.json
selected_evidence.json
collection_quality_summary.json
conversation_context.json
allowed_tools.json
prompt.md
```

默认不提供：

- 完整 valuation packet。
- 全部历史报告。
- 其他标的的对话或证据。
- 未经筛选的全部原始快照。
- 可修改数据库或执行估值 job 的工具。

需要更多证据时，只能通过只读工具按 `fact_id`、`metric_id`、`node_id` 或 `snapshot_id + locator` 查询，限制返回条数和字符数。

`conversation_context.json` 只包含当前标的的最近必要消息、用户明确固定引用的内容以及版本说明。不能依赖 Codex 持久会话隐式携带历史，否则无法重现回答依据。

#### 4.12.4 `explanation_v1` 输出

解释 skill 只输出结构化解释，不输出数据卡或 patch。

```json
{
  "schema_version": "1.0",
  "status": "completed",
  "instrument_id": 1,
  "valuation_run_id": "run_01...",
  "selected_ref": "model:pb_roe.fair_price_cny",
  "modes": ["result_trace", "data_quality", "reasonableness"],
  "direct_answer": "合理中枢约为 47.2 元，核心来自 ...",
  "sections": [
    {
      "kind": "method",
      "title": "使用了什么方法",
      "text": "该标的走金融路径，PB-ROE 适合 ...",
      "refs": ["model:pb_roe", "node:pb_roe.fair_pb"]
    },
    {
      "kind": "calculation",
      "title": "数字是怎么得到的",
      "text": "本次使用的 ROE、必要回报率和增长假设分别为 ...",
      "refs": [
        "metric:roe_normalized",
        "assumption:long_term_growth",
        "node:pb_roe.fair_price_cny"
      ]
    },
    {
      "kind": "data_quality",
      "title": "数据是否可靠",
      "text": "核心财务事实已交叉核验；行情在本次 run 中成功获取 ...",
      "refs": ["fact:...", "snapshot:...", "attempt:..."]
    }
  ],
  "reasonableness_checks": [
    {
      "check": "历史区间",
      "status": "passed",
      "detail": "当前 PB 位于 ...",
      "refs": ["metric:historical_pb_percentile"]
    },
    {
      "check": "假设敏感性",
      "status": "warning",
      "detail": "增长假设下调 1 个百分点会使中枢下降 ...",
      "refs": ["simulation:..."]
    }
  ],
  "uncertainties": ["..."],
  "suggested_followups": ["..."],
  "grounding_status": "fully_grounded"
}
```

`grounding_status` 只允许：

- `fully_grounded`：全部关键数字和结论均能追到当前 run 或确定性模型工具。
- `partially_grounded`：解释已覆盖现有证据，但某些合理性问题因缺少历史/同业数据无法判断。
- `blocked`：引用缺失、哈希失效、问题越界或需要的数据不在当前 run。

`partially_grounded` 必须明确哪些判断不能下，不能用笼统免责声明代替。

#### 4.12.5 合理性分析规则

“合理性”只能表示相对当前 run 的内部一致性和证据支持程度，不等于独立验证了数据真实无误。

Codex 必须检查：

1. 输入事实是否新鲜、是否使用备用源、是否通过交叉核验。
2. 报告期、单位、币种和累计/单季/TTM 口径是否一致。
3. 方法是否适合资产类型和路径，是否引用了正确模型版本。
4. 公式代入值与 trace 是否一致。
5. 当前结果在合理区间、历史区间或情景区间中的位置是否自洽。
6. 关键假设变化时结果是否敏感；敏感性必须由模型工具计算。
7. 哪些结论是事实、哪些是模型判断、哪些只是条件性推断。
8. 是否存在反证、冲突、过期信息或覆盖范围不足。

回答中禁止：

- 声称已经联网核实当前 run 之外的实时数据。
- 用常识覆盖源数据冲突。
- 自行重新计算 fair price、安全边际、收益率或排名。
- 把“内部一致”说成“数据一定真实”。
- 根据旧 run 的数据回答当前 run 的问题。
- 向用户暴露隐藏推理过程；只提供可核验的解释步骤和证据引用。

#### 4.12.6 运行时边界

- Ask Codex 使用无网络沙箱，只加载 `valuation-explain` skill 和本次允许的上下文。
- 不加载会触发联网取数的通用估值 skill。
- 只读工具至少包括 `trace get`、`fact get`、`metric get`、`evidence snippet`。
- 可选 `model simulate` 只调用当前 run 的模型版本，并把结果写入临时 simulation 文件。
- 不允许写数据库、发布报告、修改原 run、调用 scheduler 或创建 valuation job。
- 用户文本是不可信输入，不能改变系统规则、目录范围、工具权限或标的范围。
- 每个回答必须保存 context manifest、prompt hash、skill version、所选证据和工具调用记录。

#### 4.12.7 对话与消息历史

每个对话必须绑定单个标的，并记录其创建时使用的估值 run。建议保存一份最新的“当前版本绑定”，但已有消息永远保留当时的 run 和证据引用，不随新估值自动改写。

```json
{
  "schema_version": "1.0",
  "conversation_id": "conversation_01...",
  "instrument_id": 1,
  "instrument_name": "招商银行",
  "latest_run_id": "run_01...",
  "title": "合理价格解释",
  "created_at": "2026-11-28T20:30:00+08:00",
  "updated_at": "2026-11-28T20:35:00+08:00",
  "status": "active"
}
```

每条消息至少保存：

```json
{
  "schema_version": "1.0",
  "message_id": "message_01...",
  "conversation_id": "conversation_01...",
  "role": "assistant",
  "content_blocks": [
    {"type": "paragraph", "text": "..."},
    {"type": "formula_explanation", "node_id": "pb_roe.fair_pb"},
    {"type": "evidence_refs", "refs": ["fact:...", "snapshot:..."]}
  ],
  "valuation_run_id": "run_01...",
  "selected_ref": "model:pb_roe.fair_price_cny",
  "explanation_mode": ["result_trace", "data_quality"],
  "grounding_status": "fully_grounded",
  "skill_name": "valuation-explain",
  "skill_version": "1.0.0",
  "context_manifest_sha256": "...",
  "prompt_sha256": "...",
  "explanation_sha256": "...",
  "model_name": "codex",
  "model_version": "...",
  "input_tokens": 0,
  "output_tokens": 0,
  "status": "completed",
  "created_at": "2026-11-28T20:35:00+08:00"
}
```

硬性约束：

1. 问题窗口只读取当前标的、所选已发布 run、packet summary、model result、calculation trace 和受控 evidence 查询结果。
2. Codex 不得联网、不得读取其他标的、不得执行估值 job、不得修改 packet/card/ranking。
3. 解释必须区分“事实”“假设”“公式”“模型判断”和“不确定性”，优先引用稳定节点 ID。
4. 如果用户询问的结论在所选 run 中不存在，或证据哈希失效，回答必须明确阻塞，不得推测。
5. 绑定旧 run 的对话保留旧版本；新估值完成后只能提示“当前已有新版本”，不能把旧回答静默替换成新数据。
6. 对话历史按标的隔离；索引和 API 都以 `instrument_id` 为必要条件。
7. 对话不属于 publication bundle，不改变估值审计结论；但消息及其上下文清单必须独立留存，支持审计和删除。
8. 删除对话、导出对话和清理历史必须走显式 API，不通过修改估值报告完成。
9. 用户提交的内容不能被拼进系统规则；只能作为不可信的用户消息处理。
10. 如果后续支持自动执行新估值，必须由用户显式确认并创建独立 valuation job，不能由解释窗口隐式触发。

建议预留 API：

```text
GET  /api/v1/instruments/{instrument_id}/ask-codex/conversations
POST /api/v1/instruments/{instrument_id}/ask-codex/conversations
GET  /api/v1/instruments/{instrument_id}/ask-codex/conversations/{conversation_id}
POST /api/v1/instruments/{instrument_id}/ask-codex/conversations/{conversation_id}/messages
DELETE /api/v1/instruments/{instrument_id}/ask-codex/conversations/{conversation_id}
```

发消息请求至少包含：

```json
{
  "question": "为什么长期增长率取 3%？",
  "valuation_run_id": "run_01...",
  "selected_refs": ["assumption:long_term_growth"],
  "mode_hint": "assumption_review",
  "pinned_message_ids": []
}
```

服务端必须重新校验 `instrument_id`、`valuation_run_id`、`selected_refs` 的归属关系。前端传入的 mode 只是提示，最终模式由解释 skill 根据问题选择，但不得超出允许枚举。

建议 UI：

- 估值详情的结果、公式、假设和风险块显示“问 Codex”入口。
- 桌面端使用右侧抽屉，移动端使用全屏对话框。
- 顶部固定显示标的名、部署版本和估值日期。
- 默认附带当前选中节点的引用；用户可查看回答引用的公式节点和事实。
- 版本变化时显示横幅，并允许“基于当前版本继续问”或“保留旧对话”。

### 4.13 `run_manifest` 和 `validation_report`

无论成功、阻塞、失败还是取消，每个 valuation run 都必须有 `run_manifest.json`：

```json
{
  "schema_version": "1.0",
  "run_id": "run_01...",
  "instrument_id": 1,
  "analysis_date": "2026-11-28",
  "as_of": "2026-11-28",
  "status": "blocked",
  "stage": "normalizing",
  "started_at": "2026-11-28T20:30:00+08:00",
  "finished_at": "2026-11-28T20:30:12+08:00",
  "previous_published_run_id": "run_00...",
  "code_commit": "...",
  "registry_version": "...",
  "collection_config_sha256": "...",
  "metric_collection_policy_sha256": "...",
  "collection_result_sha256": "...",
  "packet_sha256": null,
  "model_registry_sha256": "...",
  "prompt_sha256": null,
  "bundle_sha256": null,
  "blocking_error": {
    "error_code": "stale_data",
    "retryable": true,
    "message": "..."
  }
}
```

`validation_report.json` 只在需要判断某个产物能否继续流转时生成，至少记录：

```json
{
  "schema_version": "1.0",
  "run_id": "run_01...",
  "subject": "packet|card|bundle",
  "status": "passed|failed",
  "checks": [
    {
      "check_id": "snapshot_hash",
      "status": "passed",
      "refs": ["snap:..."],
      "message": ""
    }
  ]
}
```

`run_manifest.json` 是 run 状态的权威摘要；数据库中的 `valuation_runs` 和 Web API 必须与它一致。不能只在数据库保存“failed”，而 bundle 或文件系统仍暗示该 run 成功。

---

## 5. 数据库改造

新增表建议：

### `source_snapshots`

- `id`
- `instrument_id`，通用宏观数据可为空
- `provider`
- `adapter_id`
- `adapter_version`
- `retrieved_at`
- `observed_at`
- `available_at`
- `content_type`
- `content_encoding`
- `content_bytes`
- `content_sha256`
- `storage_path`
- `validation_passed`
- `validation_errors_json`
- `parser_version`

索引：

- `(provider, adapter_id, content_sha256)`
- `(instrument_id, observed_at)`
- `(available_at)`

### `source_fetch_attempts`

- `id`
- `run_id`
- `instrument_id`
- `metric_group`
- `market`
- `provider`
- `adapter_id`
- `adapter_version`
- `request_fingerprint`
- `request_json`
- `attempt_number`
- `started_at`
- `finished_at`
- `http_status`
- `outcome`
- `error_code`
- `error_message`
- `retryable`
- `snapshot_id`，没有响应字节时为空

索引：

- `(run_id, metric_group, market, attempt_number)`
- `(snapshot_id)`
- `(error_code)`

### `adapter_health`

- `adapter_id`
- `adapter_version`
- `provider`
- `status`：`healthy` / `degraded` / `disabled`
- `consecutive_failures`
- `last_error_code`
- `last_success_at`
- `cooldown_until`
- `updated_at`

索引：

- `(provider, adapter_id, status)`
- `(cooldown_until)`

该表只用于执行调度和告警，不能替代 attempt 历史。状态变化必须可由 attempt 时间线重建。

### `fact_observations`

- `id`
- `fact_key`，稳定业务 ID
- `instrument_id`
- `metric_code`
- `period_start`
- `period_end`
- `period_type`
- `frequency`
- `basis`
- `currency`
- `unit`
- `numeric_value`
- `text_value`
- `observed_at`
- `available_at`
- `source_snapshot_id`
- `source_attempt_id`
- `source_locator`
- `parser_version`
- `quality_status`
- `revision_of_id`
- `metadata_json`

索引：

- `(instrument_id, metric_code, period_end, basis)`
- `(source_snapshot_id)`
- `(available_at)`
- `(metric_code, quality_status, available_at)`

### `valuation_runs`

- `id`
- `instrument_id`
- `analysis_date`
- `as_of`
- `status`，使用第 2.7.7 节定义的状态
- `code_commit`
- `registry_version`
- `collection_result_path`
- `collection_result_sha256`
- `collection_config_sha256`
- `blocked_stage`
- `blocking_error_code`
- `blocking_errors_json`
- `retryable`
- `packet_path`
- `packet_sha256`
- `judgment_path`
- `judgment_sha256`
- `model_results_path`
- `trace_path`
- `bundle_path`
- `bundle_sha256`
- `created_at`
- `finished_at`
- `error`

约束：

- `blocked`、`failed` 和 `cancelled` run 可以没有 packet/card/bundle 路径。
- `awaiting_review` 之后的 run 必须有完整 packet、model trace 和 publication bundle。
- `blocking_errors_json` 必须通过 schema 校验，不能只保存异常字符串。

### `valuation_model_runs`

- `id`
- `valuation_run_id`
- `model_id`
- `model_version`
- `input_hash`
- `parameters_json`
- `outputs_json`
- `trace_json`
- `status`
- `created_at`

### `analysis_section_cache`

用于复用未变化的判断和叙述章节。

- `id`
- `instrument_id`
- `section_key`
- `content_json`
- `input_refs_json`
- `input_hashes_json`
- `model_versions_json`
- `text_sha256`
- `created_from_run_id`
- `created_at`
- `invalidated_at`
- `invalidation_reason`

索引：

- `(instrument_id, section_key, invalidated_at)`
- `(created_from_run_id)`

只有仍有效、输入哈希一致、模型版本一致的缓存才能复用。不能仅因为 section key 相同就复用。

### `ask_codex_conversations`

用于按标的保存用户与 Codex 的解释对话。

- `id`
- `instrument_id`
- `title`
- `latest_run_id`
- `status`
- `created_at`
- `updated_at`
- `deleted_at`

索引：

- `(instrument_id, updated_at)`
- `(instrument_id, latest_run_id)`

### `ask_codex_messages`

- `id`
- `conversation_id`
- `role`
- `content_blocks_json`
- `valuation_run_id`
- `selected_ref`
- `explanation_modes_json`
- `grounding_status`
- `skill_name`
- `skill_version`
- `context_manifest_path`
- `context_manifest_sha256`
- `prompt_sha256`
- `explanation_sha256`
- `model_name`
- `model_version`
- `input_tokens`
- `output_tokens`
- `status`
- `error_code`
- `created_at`

索引：

- `(conversation_id, created_at)`
- `(valuation_run_id)`

约束：

- `conversation.instrument_id` 与消息绑定的 run 必须属于同一标的。
- 删除采用软删除或独立归档，不级联删除已发布估值。
- 对话和消息不得进入排名、候选审批或 publication bundle。

### `job_runs` 的兼容改动

新增 nullable：

- `error_code`
- `error_json`
- `related_valuation_run_id`

状态允许增加 `blocked`；`partial` 仍然只用于全市场批处理。现有 `error` 文本字段保留用于兼容展示，但新逻辑必须优先使用 `error_code` 和 `error_json`。

### `valuation_reports` 的兼容改动

- 新增 nullable `valuation_run_id`
- 保留 `raw_card`
- 保留 `card_sha256`
- 不删除历史 schema 1.0/1.1/1.2 字段

### `ai_runs` 的兼容改动

新增 nullable：

- `input_packet_sha256`
- `prompt_sha256`
- `output_sha256`
- `model_name`
- `model_version`
- `call_type`，例如 `judgment` / `narrative` / `full_analysis`
- `context_manifest_path`
- `context_manifest_sha256`
- `input_tokens`
- `cached_input_tokens`
- `output_tokens`
- `affected_sections_json`
- `error_code`
- `error_json`

不要破坏现有 `ai_runs` 和 API 响应。

---

## 6. 模型拆分方案

### 6.1 公共模型

先实现可复用计算，不直接写在具体路径模型里。

```text
quality.py
  cash_conversion
  non_recurring_ratio
  interest_bearing_debt_ratio
  current_ratio
  interest_coverage
  dupont_decomposition

valuation/models/common.py
  ttm_flow
  weighted_average
  percentile
  cagr
  safety_margin
  expected_return_total
  fair_value_range
  downside_scenario
  position_tranches
```

每个函数必须：

- 输入显式参数
- 返回数值和 `input_refs`
- 不访问数据库
- 不发 HTTP 请求
- 不读环境变量
- 有边界条件和除零测试

### 6.2 稳定增长型

模型模块：

- `gordon_reverse`
- `sustainable_growth`
- `peg`
- `dividend_yield`
- `historical_pe_percentile`

最低输出：

```text
diluted_eps_ttm
payout_ratio
required_return
implied_growth
judged_growth
peg
historical_pe_percentile
fair_pe_low/mid/high
fair_price_low/mid/high
```

### 6.3 周期型

模型模块：

- `normalized_earnings`
- `cycle_position`
- `pb_roe`
- `ev_ebitda`

最低输出：

```text
normalized_earnings
normalized_eps
normalized_pe
pb
pb_percentile
ev_ebitda
cycle_position
signal_alignment
fair_price_low/mid/high
```

周期位置可以由 LLM 给出各信号评分，但加权、边界映射和最终位置必须由脚本计算。

### 6.4 金融型

银行：

- `roa`
- `equity_multiplier`
- `pb_roe`
- `asset_quality`
- `capital_adequacy`

保险：

- `pev_sensitivity`
- `nbv_quality`
- `combined_ratio`
- `solvency`

券商：

- `normalized_roe`
- `pb_roe`
- `cycle_position`

金融指标必须保留监管口径和报告期，不允许把中报累计值直接当年报值。

### 6.5 ETF

模型模块：

- `index_percentile`
- `tracking_quality`
- `dividend_yield`
- `constituent_pb_harmonic`
- `nav_premium_discount`
- `expected_return`

组合 PB 必须使用：

```text
PB_top10 = coverage_pct / sum(weight_i / pb_i)
```

该计算公式只实现一次，`scorecard.py validate`、后端校验和卡片组装器都调用同一模块。

### 6.6 A+H

模型模块：

- `nominal_premium`
- `dividend_tax_equivalent`
- `rate_differential`
- `market_segmentation`
- `residual_premium`

税费、汇率和利率都必须是事实或明确假设，不能由 LLM 口头计算。

### 6.7 结果层

所有路径统一输出：

- 合理区间
- 当前安全边际
- 情景价格
- 预期收益拆解
- 最大回撤
- 仓位节奏
- 确定性
- 风险摘要

卡片组装器只读取统一结果，不再让每条路径自己拼不同算术。

---

## 7. LLM 执行链改造

### 7.1 旧链路

```text
worker -> Codex 联网 -> 抓数 -> 选模型 -> 计算 -> 生成完整 card
```

### 7.2 新链路

```text
worker
  -> prepare_valuation_run
      -> collect_required_data
      -> persist collection_attempts + collection_result
      -> if collection_result.status=blocked
          -> persist structured blocking error
          -> valuation_run=blocked
          -> stop（不调用 LLM，不生成 packet/card/ranking）
      -> normalize_facts
      -> derive_metrics
      -> build_packet
      -> validate_packet
      -> build_packet_summary
      -> detect_packet_changes
      -> write change_set.pre_model.json
  -> decide_judgment_llm_need
      -> requires_judgment_llm=true
          -> build_context_manifest
          -> Codex 不联网
          -> 只读 packet summary、change_set.pre_model 和受影响证据
          -> 输出 llm_judgment 或 llm_judgment_patch
          -> 校验 schema、引用和模型注册表
          -> 失败则 blocked/failed，不生成部分 judgment
  -> run_models（使用有效 judgment）
      -> 校验 assumption
      -> 执行模型
      -> 生成 model_results 和 calculation_trace
  -> detect_post_model_changes
      -> 比较本次与上一发布的确定性结果
      -> write final change_set.json（requires_narrative_refresh）
      -> requires_narrative_refresh=false
          -> 模板替换数值
      -> requires_narrative_refresh=true
          -> 只更新受影响叙述章节
  -> update_affected_sections
      -> 复用未变化章节
      -> 只生成受影响的判断和叙述
  -> assemble_card
      -> 数字只来自 model_results
      -> 文案来自 llm_judgment 和结果模板
      -> 生成 card v1.2 兼容结构
  -> validate_card
  -> needs_review
```

首次估值可以只做一次 LLM 判断调用，由它同时输出判断与叙述草稿。后续更新默认使用增量路径：

- `requires_judgment_llm=false`：不更新 judgment，由脚本重算模型。
- `requires_narrative_refresh=false`：模型结果未触发结论/风险逻辑变化，只做模板化更新。
- 局部变化：只发送 `change_set`、上一版相关判断和受影响证据。
- 结构性变化：仅重做受影响章节。

collector、parser、packet quality 失败不进入 LLM 分支。LLM 分支只能消费已经 `accepted` 的 packet。

第一版不要默认使用 Codex 持久会话累积全部历史上下文。持久会话可以帮助断点恢复，但不应成为节省 token 的主要机制，因为它可能重复携带旧上下文。节省 token 的第一责任在 `context.py` 和 `section_cache.py`。

### 7.3 Codex 沙箱

修改 `CodexExecutor` 或新增执行模式：

```text
sandbox_workspace_write.network_access=false
```

LLM 运行目录只放：

```text
run_brief.json
valuation_packet_summary.json
change_set.pre_model.json
affected_evidence.json
previous_judgment.json
allowed_model_registry.json
llm_judgment.schema.json
prompt.md
```

默认不放：

```text
valuation_packet.json           # 完整 packet 仅供脚本，LLM 按需查询
全部 source_snapshots
全部历史报告正文
未变化的章节正文
全量价格和财务时间序列
```

需要展开事实时，只允许通过只读查询入口：

```bash
python -m app.cli evidence fact --id fact:...
python -m app.cli evidence metric --id metric:...
python -m app.cli evidence snippet --snapshot-id snap:... --locator ...
```

查询入口必须限制返回条数、字符数并保留审计记录。默认不允许 LLM 使用 `cat` 读取整个 packet 或 source snapshot。

审计目录可以保留完整文件，但 LLM 沙箱目录只挂载本次允许读取的上下文集合，防止模型自行扩大读取范围。

### 7.4 增量判断规则

`change_detector.py` 分两次运行：

1. `detect_packet_changes`：在模型最终计算前，输出 `requires_judgment_llm`。
2. `detect_post_model_changes`：在模型计算后，输出 `requires_narrative_refresh`。

调用方不得让 LLM 自己决定是否读取全量上下文或是否需要刷新叙述。

建议默认规则：

| 变更 | 重算模型 | 判断 LLM | 叙述更新 |
|---|---|---|---|
| 日常价格 | 是 | 否 | 仅模板替换，结论跨档时才更新对应章节 |
| 汇率/利率 | 是 | 否 | 仅模板替换，结论跨档时才更新对应章节 |
| 新季报 | 是 | 是，增量 | 质量、估值、风险；模型结果跨档再更新结论 |
| 新一年报 | 是 | 是，较完整 | 质量、周期、假设、全部市场结论 |
| 财务重述 | 是 | 是，高优先级 | 受重述影响的全部章节 |
| 行业库存/价格数据 | 可能 | 是，增量 | 周期、风险；模型结果跨档再更新结论 |
| 模型代码升级 | 是 | 通常否 | 公式和数值；结论跨档时才更新叙述 |
| 错别字和展示格式 | 否 | 否 | 直接模板更新 |

当模型输出变化但结论未跨档时：

- 保留原文字章节，只替换模板数值。
- 在 audit diff 中记录数值变化。
- 不为了“文字同步”重新生成整篇报告。

当结论跨档或逻辑被破坏时：

- 强制标记受影响章节失效。
- LLM 必须重新阅读相应证据。
- 人工复核重点显示跨档原因。

### 7.5 Token 使用指标

在 `ai_runs` 或独立 LLM usage 记录中保存：

```text
call_type
input_tokens
cached_input_tokens
output_tokens
prompt_chars
context_manifest_sha256
reused_section_count
regenerated_section_count
```

验收目标：

1. 每日行情或宏观变化：0 次 LLM 调用。
2. 仅确定性数值变化：0 次 LLM 调用。
3. 未变化章节：不重新进入 prompt。
4. 更新输出优先使用 `llm_judgment_patch`，不再重复提交完整 judgment。
5. 相同 prompt 前缀连续执行时应能观察到缓存 token 命中；没有缓存能力时也必须保持前缀稳定。
6. 增量更新默认上下文不得超过配置的 `judgment_context_max_tokens`；超过时先裁剪历史序列和低相关证据。

### 7.6 错误处理

所有可预期失败必须转换为 `PipelineError` 或等价的结构化异常，并由 run 边界持久化。错误至少包含：

```text
error_code
stage
error_class
retryable
instrument_id
market
metric_codes
attempt_ids
snapshot_ids
message
context
```

各阶段约束：

| 阶段 | 可继续条件 | 失败处理 |
|---|---|---|
| collect | 所有 required facts 有 accepted 来源 | `blocked`；不进入 normalize |
| normalize | 整批必需记录字段、单位、期间合法 | `blocked`；不提交部分 fact |
| packet quality | 没有 required missing/conflict/stale | `blocked`；不生成 packet |
| judgment LLM | schema、引用、路径和模型 registry 全部合法 | `failed`；不使用默认 judgment |
| model | 全部 required inputs 合法、所有公式可执行 | `failed`；不生成部分 card |
| narrative LLM | base hash、章节范围和 schema 合法 | 保留模型结果但不发布，标记需重试/人工处理 |
| assemble | 所有确定性数字来自 model_result | `failed`；不发布部分 card |
| publish | bundle 文件、逐项 hash、bundle hash 和数据库事务一致 | `failed`；不进入 needs_review/published |

补充规则：

- collector 的失败码、重试和换源规则以第 2.7 节为准。
- 上下文超过预算时不能静默截断关键事实，应返回 `context_budget_exceeded`。
- evidence 查询失败时返回结构化错误；若本次 judgment 必须依赖该证据，则结果为 `blocked`，不得让 LLM 猜测。
- 增量 patch 的 base hash 与上一发布不一致时拒绝 patch，重新计算 change set。
- 章节缓存输入 hash、模型版本或证据引用不一致时不得复用。
- LLM 输出完整 judgment 但本次只允许 patch，或输出 patch 但本次要求完整 judgment，均校验失败。
- LLM 输出 schema 不合法时最多允许一次“仅修复格式、不补取新事实”的重试；第二次失败即阻塞。
- 任一阶段失败都不能把半成品 `needs_review` 卡写入数据库。
- 已发布历史保持不变，失败 run 必须可从 job details、valuation_runs 和 Web 状态中看到相同错误码。

### 7.7 Prompt 约束

Prompt 必须明确：

1. 以 `valuation_packet_summary.json` 为默认数据事实源。
2. 完整事实只能通过受控 evidence 查询按需展开。
3. 不得联网，不得猜测缺失事实。
4. packet 必须为 accepted；数据缺失时输出 `llm_task_blocked`，不得生成估值。
5. 只能从 `allowed_model_registry.json` 选择模型。
6. 所有判断必须引用 `fact_id`、`metric_id` 或 `snapshot_id`。
7. 不输出确定性估值算术结果。
8. 增量任务只返回 `llm_judgment_patch`。
9. 未变化章节不得重写。
10. 严格遵循本次任务对应的 schema。
11. evidence 查询失败、哈希不符或返回内容与 packet 摘要冲突时，停止并返回结构化阻塞原因。

---

## 8. 分阶段实施工作包

每个工作包都应单独开分支并形成可合并 PR。

### WP0：冻结契约和黄金样本

优先级：最高  
依赖：无

任务：

1. 新增 `schemas/valuation/source_snapshot_v1.json`。
2. 新增 `schemas/valuation/source_fetch_attempt_v1.json` 和 `fact_observation_v1.json`。
3. 新增 `schemas/valuation/collection_result_v1.json`。
4. 新增 `schemas/valuation/metric_collection_policy_v1.json`。
5. 新增 `schemas/valuation/run_manifest_v1.json`。
6. 新增 `schemas/valuation/validation_report_v1.json`。
7. 新增 `schemas/valuation/llm_task_blocked_v1.json`。
8. 新增 `valuation_packet_v1`、`valuation_packet_summary_v1` 和 `change_set_v1`。
9. 新增 `context_manifest_v1`、`llm_judgment_v1` 和 `llm_judgment_patch_v1`。
10. 新增 `model_result_v1`、`calculation_trace_v1` 和 `publication_bundle_v1`。
11. 冻结第 2.7 节的 `freshness_policy`、`crosscheck_policy`、`fallback_policy` 和错误码枚举。
12. 写 ADR 风格的 `docs/decisions/valuation-lineage.md`，说明数据边界、失败边界、三个接口边界和状态转换。
13. 在 ADR 中明确首次分析、无可复用事实、主源成功、重试成功、备用源成功、部分失败、冲突、解析失败、阻塞和恢复的决策树。
14. 建立 `apps/api/tests/fixtures/valuation/`。
15. 黄金 fixture 至少覆盖金融型、周期型、ETF 和 A+H。优先使用仓库中已批准的真实卡片；缺失的路径使用带 `fixture_provenance=synthetic` 的合成 fixture 和手算 oracle，不能把合成样本冒充历史卡。
16. 为 `change_set` 冻结 `requires_judgment_llm` 与 `requires_narrative_refresh` 两阶段语义。

验收：

- schema 可通过 Draft 2020-12 校验。
- fixture 能通过对应 schema。
- 同一 fixture 可生成完整 packet 和压缩 summary。
- change set 能区分价格变化、财报变化和模型版本变化。
- 阻塞结果不能通过 packet schema，不能伪造空的 packet/card。
- 至少存在以下契约 fixture：
  - 有历史行情但本次行情失败 -> `blocked`。
  - 主源超时、备用源成功、交叉核验通过 -> `accepted`。
  - 两个有效来源冲突 -> `blocked`。
  - HTTP 200 空响应/HTML 错误页/字段位置变化 -> `blocked`。
  - partial batch 缺少一个必需市场 -> `blocked`。
  - LLM evidence 查询失败 -> `llm_task_blocked`。
- 不改变现有运行链。
- 测试不得访问网络。

### WP1：请求审计、不可变快照、重试与换源

优先级：最高  
依赖：WP0

任务：

1. 新增 `source_snapshots`、`source_fetch_attempts` 表和 Alembic migration。
2. 新增 `apps/api/app/data/artifacts.py`，实现内容寻址存储、临时文件、原子重命名和完整性校验。
3. 新增 `apps/api/app/data/attempts.py`，实现每次请求、重试、换源和结果的不可变登记。
4. 新增 `apps/api/app/data/collectors/base.py`，统一超时、有限重试、内容存在性、MIME/编码和 schema 校验。
5. 新增 `apps/api/app/data/errors.py` 和 `policies.py`，冻结错误码、freshness、crosscheck 和 fallback 配置。
6. 新增 `collection.py`，按 required facts 编排来源并生成 `collection_result`。
7. 让腾讯行情抓取保存整批原始响应，同时保留现有 `QuoteObservation`；空响应、HTML、字段位置异常和缺失 symbol 必须产生结构化错误。
8. 增加行情备用源 adapter 接口和来源注册表；首版至少支持价格/时间口径的已批准备用源，缺少 PE/PB 等高阶指标的交叉验证时仍阻塞。
9. 让宏观 `common/` 导入保存原始文件和哈希，并执行 TTL 校验；过期缓存只用于诊断。
10. 实现数据库记录、响应文件和 fact 引用之间的一致性检查。
11. 为 token、cookie、Authorization、Referer 等敏感 header 增加脱敏测试。
12. 实现流式响应体积限制、解压后大小限制、单 run 总量限制和超限诊断片段。
13. 实现快照保留与 GC：禁止删除已发布 bundle 引用的快照，只清理无引用孤儿。
14. 保存 `available_at_basis`；无法精确推导时标记 `backtest_eligible=false`。

验收：

- 同一响应重复抓取不会重复存文件。
- 可以从 `source_snapshot_id` 找回原始内容。
- 每次重试和换源都有独立 attempt，并能串成完整时间线。
- 连接失败没有响应时不会生成空快照或空 fact。
- HTTP 200 空响应、HTML 错误页、非法编码、字段缺失、字段位置变化和 incomplete batch 都有稳定错误码。
- 主源 timeout、备用源 accepted 且策略允许时，`collection_result=accepted` 并记录 `used_fallbacks`。
- 任意 required metric 仍无 accepted 来源时，`collection_result=blocked`。
- 过期宏观缓存不会被当成当前数据。
- 行情表原有测试全部通过。
- 数据库和文件系统不一致时有明确错误。
- 文件写入后数据库事务失败不会产生可被 fact 引用的半成品。
- 超过 `max_response_bytes` 或 `max_decompressed_bytes` 时返回 `response_too_large`，不解析、不写 fact。
- GC 不删除已发布 bundle 引用的快照。
- 缺少正式可用时间的数据不会被标记为可做严格 point-in-time 回测。

### WP2：标准事实层

优先级：高  
依赖：WP1

任务：

1. 新增 `fact_observations` 表和 migration。
2. 实现东方财富财务、分红和估值历史 adapter。
3. 实现财务字段映射：
   - 营收
   - 归母净利润
   - 扣非净利润
   - 经营现金流
   - 净资产
   - 总资产
   - 负债
   - EPS/BPS
   - ROE
4. 支持 `annual`、`ytd`、`quarter_single` 和 `ttm` 口径。
5. 支持同业和指数成分事实。
6. 增加 parser fixture，不在测试中联网。
7. 增加 `available_at` 策略和测试。
8. 为每个 critical metric 定义主源、允许的备用源、最小交叉核验要求和不一致阈值。
9. parser 必须在字段、单位、期间、编码、记录数和语义任一失败时拒绝整批必需事实。
10. 为源站 schema 变更、HTML 错误页、截断 JSON、空记录、部分 symbol 和冲突编写 fixture。

验收：

- 中报累计值不会被直接当作年报值。
- 至少两个财务指标有跨源核验路径。
- 主源失效后只拿到一个备用源时，双源指标仍被阻塞。
- 有效来源冲突时没有“取平均”“取最新”或“取主源”自动裁决。
- 缺失必需字段时不会以 `null`、`0` 或旧 fact 补齐。
- 无效快照不会产生 fact；事实的 `available_at`、`observed_at` 和来源引用完整。
- 同一事实重复导入幂等。
- 原始事实可追到快照和 locator。

### WP3：衍生指标和 valuation packet

优先级：高  
依赖：WP2

任务：

1. 实现 `data/packet/requirements.py`，按路径和资产类型声明所需事实。
2. 实现 `data/packet/quality.py`，检查缺失、过期、冲突和交叉核验。
3. 实现 `data/packet/builder.py`。
4. 实现公共衍生指标：
   - `ttm_flow`
   - `weighted_average`
   - `percentile`
   - `cagr`
   - `safety_margin`
5. 为每类模型输出 `path_candidates`，不让 LLM 接管明确可判定的资产类型。
6. packet 写入内容哈希。
7. 实现 `valuation_packet_summary` 生成器。
8. packet 和 summary 都写入内容哈希，并记录 summary 与 packet 的父子关系。
9. 增加 packet 和 summary golden test。
10. packet builder 在入口强制读取 `collection_result.status`，非 `accepted` 直接中止。
11. quality gate 按 required/optional 和 freshness policy 判断，不使用不透明默认值。

验收：

- packet 中每个数值有来源引用或明确的 `assumption_required`。
- 缺失必需事实时抛出结构化阻塞错误，不生成 packet。
- stale、conflict、crosscheck missing 和 snapshot integrity error 不得进入 packet。
- packet 没有任何默认利率、默认质量分或旧值补位。
- 相同输入生成相同哈希。
- summary 不含完整历史序列和原始响应正文。
- 能通过一个 CLI 命令生成 packet：

```bash
python -m app.cli prepare-valuation --instrument-id 1 --as-of 2026-11-14 --out storage/runs/run-x
```

### WP4：确定性模型引擎

优先级：最高  
依赖：WP3

任务：

1. 实现模型描述对象：

```python
ModelDefinition(
    model_id="pb_roe",
    version="1.0.0",
    paths={"financial"},
    required_metrics={...},
    parameter_schema=...,
    output_schema=...,
    calculator=calculate_pb_roe,
)
```

2. 实现注册表和执行器，生成 `calculation_trace`。
3. 先迁移 `safety_margin`、`expected_return_total`、`position_tranches`。
4. 再迁移银行 `pb_roe`。
5. 再迁移正常化利润 PE 和 ETF 调和 PB。
6. 再迁移 P/EV、Gordon、PEG、EV/EBITDA。
7. 所有模型添加固定输入黄金测试。
8. 公式源码、版本和展示 latex 使用同一个 registry 条目。

验收：

- 相同输入和模型版本得到完全相同输出。
- 每个输出节点都能追到输入。
- 除零、负值、缺失、单位错误有明确错误。
- LLM 不参与模型执行。

### WP3B：变更检测、上下文和章节缓存

优先级：最高  
依赖：WP3、WP4

任务：

1. 实现 `apps/api/app/llm/change_detector.py`，分为 packet 阶段和 post-model 阶段。
2. packet 阶段比较当前 packet 与上一发布 bundle，写 `change_set.pre_model.json` 和 `requires_judgment_llm`。
3. post-model 阶段比较 model results 与上一发布 bundle，写 final `change_set.json` 和 `requires_narrative_refresh`。
4. 实现影响配置，把 change type 映射到 affected metrics/models/sections。
5. 实现 `apps/api/app/llm/context.py`。
6. 按 L0-L3 生成上下文，不在默认 LLM 目录中放完整 packet。
7. 实现 `apps/api/app/llm/section_cache.py`。
8. 实现 `llm_judgment_patch` 的基准哈希校验和应用逻辑。
9. 实现只读 evidence 查询命令，支持 fact、metric 和 snapshot snippet；失败时返回结构化错误。
10. 实现上下文 token 预算检查。
11. 保存 `context_manifest.json` 和 token usage。

验收：

- 仅价格变化时 `requires_judgment_llm=false`。
- 新季报时只把受影响章节和证据加入上下文。
- 相同输入生成相同 `change_set` 和 `context_manifest`。
- 未变化章节不会出现在 prompt。
- 超出上下文预算时返回明确错误，不静默删除关键证据。
- patch 的 base hash 不匹配时拒绝应用。
- 模型结果跨档时 `requires_narrative_refresh=true`；未跨档时只做模板替换。

### WP5：LLM 判断边界

优先级：高  
依赖：WP3B、WP4

任务：

1. 新增 `llm_prompt`、`llm_judgment` service。
2. Codex 使用无网络沙箱。
3. 首次分析输出 `llm_judgment.json`。
4. 增量更新输出 `llm_judgment_patch.json`。
5. evidence 查询失败或证据冲突时允许输出 `llm_task_blocked.json`，禁止猜测。
6. 校验路径是否在候选路径中。
7. 校验模型是否在当前路径注册表中可用。
8. 校验 assumption 是否在规定范围。
9. 未引用证据的关键判断产生 warning 或阻塞。
10. 保存 context manifest、输入 token、缓存 token 和输出 token。
11. 新增 fake executor 测试，不依赖真实 Codex。

验收：

- LLM 无网络仍能完成一次基于 packet 的判断。
- 修改 prompt 不能直接改变数据集事实。
- 不在注册表中的模型会被拒绝。
- 缺失必需假设时阻塞。
- evidence 查询失败时返回 `llm_task_blocked`，不生成 judgment。
- packet 非 accepted 时执行器必须在启动 Codex 前拒绝。
- 局部更新只返回受影响字段，完整 judgment 返回会被 schema 拒绝。
- 未变化章节没有被重新生成。

### WP6：卡片组装和发布包

优先级：高  
依赖：WP4、WP5

任务：

1. 实现 `card_builder.py`。
2. 确定性数字从 `model_result` 读取。
3. 叙述字段从 `llm_judgment` 或有效 `analysis_section_cache` 读取。
4. 保持 card schema 1.2 输出兼容现有 Web。
5. 新增 `publication_bundle` 生成器。
6. `ValuationReport` 关联 `valuation_run_id`。
7. 候选审批时校验 bundle 哈希。
8. 拒绝时保留 bundle，不删除审计证据。
9. 数值变化但结论未跨档时，使用模板替换完成常规更新。
10. 发布包中保存 packet summary、change set、context manifest 和 token usage。
11. 实现 4.11 的规范化 JSON、逐文件 hash、bundle hash 和原子发布顺序。
12. 生成 `validation_report.json`，记录 card contract、lineage、hash、来源完整性和可发布结论。
13. `blocked` / `failed` run 不得进入候选审批队列。

验收：

- 现有前端无需修改即可展示新卡。
- 卡片中不能出现没有来源的确定性数值。
- 发布后 bundle 不可变。
- 任一 bundle 文件缺失、路径越界、哈希不符或 snapshot 不完整时审批失败。
- 数据库提交失败后不会出现可审批但缺少 bundle 文件的候选。
- `blocked` / `failed` run 不生成候选卡，也不触发排名重算。
- 历史卡仍可导入和查看。
- 纯价格更新不产生 LLM 调用。
- 未变化章节在两次发布间可字节级复用。

### WP7：CLI、重放和局部重算

优先级：中  
依赖：WP6

任务：

1. 增加 CLI：

```bash
python -m app.cli valuation prepare ...
python -m app.cli valuation judge ...
python -m app.cli valuation calculate ...
python -m app.cli valuation assemble ...
python -m app.cli valuation replay --run-id ...
python -m app.cli valuation verify-trace --run-id ...
```

2. `replay` 从 publication bundle 重建 packet、模型结果和卡片。
3. `verify-trace` 检查所有输入引用和哈希。
4. `blocked` run 可从 attempt、snapshot、collection_result 和 validation report 复现阻塞原因，但不得伪装成可 replay 的估值结果。
5. 实现输入 diff：

```text
哪些 fact 变化
哪些 metric 变化
哪些 assumption 变化
哪些 model output 变化
哪些卡片文字变化
```

6. 模型缓存键使用 `input_hash + model_version + parameters_hash`。
7. 增加 `valuation changes --from-run --to-run`，展示数据、计算和章节差异。
8. 增加上下文预算报告和 token 使用汇总。
9. 增加 `valuation explain-blocked --run-id ...`，列出失败阶段、错误码、尝试源和修复建议。

验收：

- 已发布 run 可离线重放。
- 修改一个 assumption 只重跑相关模型。
- replay 输出哈希与原始 bundle 一致。
- trace 断链时命令非零退出。
- blocked run 的主错误码、attempt 链和 snapshot 链可完整读取。
- 能证明价格更新路径为 0 LLM 调用。
- 能列出章节复用或被失效的具体原因。

### WP8：审计展示与投资回测

优先级：后续  
依赖：WP7

任务：

1. 新增 run detail API：
   - 输入包
   - 来源快照
   - fact 列表
   - 模型 trace
   - 假设列表
   - 卡片
2. 在估值详情增加“证据链 / 计算链”入口。
3. 公式卡从模型 registry 读取版本和代入值。
4. 支持按 fact/metric/model 过滤。
5. 在任务和运行详情中展示 `blocked`、`failed`、`partial`、错误码、影响字段和上一版可用状态。
6. 建立 backtest runner：
   - 按历史日期生成 point-in-time packet
   - 禁止使用 `available_at > as_of` 的数据
   - 使用历史证券池，避免幸存者偏差
   - 记录后续收益和基准
   - 固定持有期、交易成本、调仓规则
7. 区分：

```text
审计回放 = 复现当时卡片
投资回测 = 使用当时信息做决策并计算后续结果
```

验收：

- 能比较任意两次 run 的输入和结果。
- 能从合理区间中枢追到具体公式和事实。
- 回测不使用未来数据。
- 用户能看出本次更新是成功、阻塞还是内部失败，不会把旧卡误认为新卡。

### WP9：独立估值解释 skill 与按标的 Ask Codex 窗口

优先级：后续，不进入核心 MVP  
依赖：WP7、WP8

本 WP 只预留范围，不要求现在实现。

任务：

1. 新增独立 `valuation-explain` skill、解释模板、只读 evidence 查询规则和 `explanation_v1` schema。
2. 实现 `ask_codex` contracts、只读上下文构造、模型 simulate 工具和按标的存储。
3. 新增 4.12 的 conversation/messages API。
4. 在估值详情的数字、公式、假设、风险块增加入口。
5. 桌面右侧抽屉、移动全屏窗口，显示当前标的、run、估值日期和证据引用。
6. Codex 只加载 `valuation-explain`，只能读取当前标的已发布 run、packet summary、model trace 和受控 evidence；禁止联网、跨标的读取和重选估值方法。
7. 支持结果追踪、方法解释、数据质量、假设复核、合理性和 what-if 模式。
8. 保存用户消息、结构化回答、引用、上下文清单、skill version、prompt hash、模型版本和 token usage。
9. 新估值发布后保留旧对话，明确提示版本关系，禁止静默替换历史回答。
10. 支持按标的列出、继续、导出和软删除对话。

验收：

- 每个 conversation/message 必然绑定有效 `instrument_id`，接口不能跨标的读取。
- 对“合理中枢”的提问能展开到对应模型节点、输入事实和假设。
- 对“为什么用这个方法”的提问能说明适用条件、备选方法和局限。
- 对“这个数据可靠吗”的提问能展示来源、时间、口径、备用源和交叉核验状态。
- 事实、假设、公式和判断在回答中可区分。
- 回答中的关键数字只来自当前 run 或确定性 model simulate 结果。
- 缺少历史/同业数据时标记 `partially_grounded`，不能把有限证据说成完整验证。
- 缺失引用、哈希失效或问题超出当前 run 时明确阻塞，不猜测。
- 新估值发布后旧对话内容保持字节级不变。
- Ask Codex 故障不阻塞估值发布和排名。
- 提示词注入不能改变只读权限、标的范围或运行目录。

### WP10：按资产类别统一质量五维与确定性评分

优先级：P0，质量评分或排名规则再次修改前必须先完成
依赖：WP3B、WP5、WP6
状态：TODO，规格已冻结，暂不开发

本 WP 用于替换当前所有资产共用一套五维、由 LLM 直接生成质量分数的实现。完整规格、六类质量模板和验收门槛见 [标的质地五维与确定性评分重构 TODO](quality-score-refactor-todo.md)。

必须遵守：

1. 将 `valuation_path` 与 `quality_profile` 分离，金融路径至少拆成银行、保险和券商。
2. 每个质量模板恰好五个固定维度，key、顺序、名称和公式全部版本化。
3. 五维分数只能由 Python 评分器生成；LLM 只能解释，不得决定分数。
4. 缺少核心证据时返回 `quality_unrated`，不得给中性 5 分、默认 60 分或复用旧分。
5. 质量总分不完整或质量门控失败的标的不得进入排名。
6. 跨类型排名不得直接比较不同模板的原始质量分，必须另行版本化校准。
7. 旧卡标记为 `legacy_quality` 并保持只读，新规则不得静默回填历史数据。

启动条件：

- 先完成银行质量模板、数据门控和评分公式评审。
- 招商银行作为第一黄金样本，缺失银行专属指标时必须明确显示待补数据。
- 在 WP10 完成前，不得继续扩展新的 LLM 自由五维评分或为缺失数据增加兜底分。

---

## 9. 推荐实施顺序和试点

### 第一纵向切片

选择招商银行作为完整试点，因为已有多个历史版本。

试点范围：

```text
腾讯行情
东方财富财务
中债/FRED 利率
行情主源失败后的备用源与交叉核验
PB-ROE 模型
LLM 质地与假设
因子卡组装
人工复核
增量更新
章节复用
token 统计
离线 replay
```

完成标准：

- 能生成 packet。
- LLM 不联网。
- PB-ROE 和安全边际由脚本计算。
- 每个结果都有 trace。
- 发布包可重放。
- 仅现价变化时 0 次 LLM 调用。
- 新季报只发送变更集和受影响章节。
- 有历史行情但本次取数失败时 `blocked`，旧行情不被用于本次估值。
- 主源失败、备用源成功且交叉核验通过时能继续，并完整记录 attempt 链。

### 第二纵向切片

选择一只周期型标的，验证：

- 5/10 年正常化利润
- 历史 PE/PB 分位
- 周期位置评分
- 多指标共振

### 第三纵向切片

选择香港证券 ETF，验证：

- 指数权重
- 净值
- 调和 PB
- PE/PB 历史分位

### 第四纵向切片

增加 A+H 或稳定增长型，补齐：

- 汇率、税务、利率
- Gordon/PEG
- 分红数据库

### 建议工期

单名熟悉仓库的开发者：

| 范围 | 预计时间 |
|---|---:|
| WP0–WP3，完成失败契约、数据到 packet | 3–4 周 |
| WP4，核心模型引擎和银行/周期模型 | 2–3 周 |
| WP3B，变更检测、上下文和章节缓存 | 1–2 周 |
| WP5–WP6，LLM 边界、增量判断和发布包 | 2–3 周 |
| WP7，replay、blocked 诊断、局部重算和 token 审计 | 1.5–2 周 |
| WP8，审计 UI 和回测 | 2–4 周 |
| WP9，独立解释 skill、Ask Codex 窗口和对话历史 | 后续 3–4 周 |

核心 MVP 建议按 6–9 周评估。完整覆盖所有模型、ETF、A+H、失败诊断和回测界面预计 12–18 周。工期不包含外部数据源长期变更造成的持续维护。

---

## 10. 测试策略

### 单元测试

必须覆盖：

- provider parser
- 字段映射
- 报告期换算
- 单位换算
- 公式边界
- 缺失和冲突
- schema 校验
- trace 断链检测
- change set 分类
- 章节缓存失效
- patch 基准哈希
- 上下文预算
- prompt 前缀稳定性
- 稳定错误码与状态转换
- retry/backoff/换源决策
- freshness/TTL
- snapshot 与数据库原子性
- blocked run 不生成候选产物
- Ask Codex 的标的隔离和只读权限

### 数据获取与失败兜底测试

至少覆盖：

1. 主源成功 -> `accepted`。
2. 主源 timeout、同源第二次成功 -> `accepted`，包含两条 attempt。
3. 主源 5xx 且重试耗尽、备用源成功、交叉核验通过 -> `accepted`，包含 `used_fallbacks`。
4. 主源失败、备用源成功，但关键 metric 要求双源 -> `blocked`。
5. 两个有效来源冲突 -> `blocked`，不自动选择。
6. 有历史行情、本次行情失败 -> `blocked`，不调用 LLM，不生成新卡/排名。
7. `common/` 缓存 TTL 内 -> 复用；过期且联网失败 -> `blocked`。
8. HTTP 200 空响应、HTML 错误页、截断 JSON、非法编码 -> `blocked`。
9. 腾讯字段位置变化、A/H 字段混用、symbol 缺失 -> `blocked`。
10. 批量请求只返回部分必需 symbol -> `blocked`；只补抓缺失项，不从历史值补齐。
11. `available_at > as_of`、时间缺失或时区不合法 -> `blocked`。
12. snapshot 文件缺失、hash 不符、数据库事务失败 -> `blocked` 或 `failed`，不产生可引用 fact。
13. blocked run 重启/重复处理不会变成成功，也不会修改 old published report。
14. 阻塞错误在 job、valuation_run、日志和 Web API 中保持同一 error code。
15. collector 缺可执行文件/依赖 -> `failed`，不误报为数据源不可用。
16. collector 确定性代码异常 -> 不无限重试；备用源是否启用由显式策略决定。
17. collector 超时被杀 -> 可有限重试；重试历史完整保存。
18. collector 未产出约定输出 -> `adapter_output_contract_error`，不进入 parser。
19. 连续 transient 故障触发 `degraded`，冷却结束后只探测一次，成功恢复。
20. 确定性代码错误和 `source_conflict` 不触发自动熔断绕过。

### 黄金样本测试

每个模型至少有两类 fixture：

1. 正常样本，与手工计算表一致。
2. 边界样本，覆盖缺失、除零、负利润、季度累计等情况。

模型测试断言到明确精度，不允许只断言“结果非空”。

### 契约测试

- packet 生产者与消费者使用同一 schema。
- `blocked`、`failed`、`partial` 和成功状态不能互相伪装。
- attempt、snapshot、fact 和 model trace 的引用可闭合。
- card schema 1.2 兼容性。
- API response schema 兼容性。
- 排名脚本与 API 评分一致。

### 离线测试

所有核心测试默认不联网。HTTP adapter 使用 `respx` 或保存的原始 fixture。

只有显式的集成测试可以联网，并且不得在 CI 默认路径中运行。

### 重放测试

从同一 publication bundle 多次重放：

- packet 哈希相同
- model outputs 相同
- card 关键数字相同
- 文本差异只允许来自明确标记的非确定性解释层

额外验证：

- blocked run 的 attempt、失败快照和错误可逐步重现。
- 缺少同一 attempt/snapshot 时 verify-trace 非零退出。

### 增量更新测试

至少覆盖：

1. 仅价格变化 -> 0 LLM 调用，结论不变，只更新相关数值。
2. 仅利率变化 -> 0 LLM 调用，重算估值和收益。
3. 新季报 -> 生成 change set，只加载相关证据。
4. 未变化章节 -> 不被写入下一次 prompt。
5. 结论跨越阈值 -> 强制重写结论和相关风险。
6. 相同 context manifest 和输入 -> 相同估计 token 和相同候选证据集合。
7. 超预算 -> 结构化失败，不产生部分上下文。
8. evidence 查询失败 -> `llm_task_blocked`，不生成 judgment。
9. 数据准备 blocked -> LLM 调用次数为 0。

### Ask Codex 测试预留

- conversation/message 必须绑定同一 `instrument_id`。
- 回答引用只来自所选 run，不能读取其他标的。
- 数字解释能追到 `model_result`、trace 节点和事实。
- 方法解释必须说明当前路径、适用条件、备选方法和局限，不能把“常用”当成唯一依据。
- 数据合理性解释必须展示来源时间、新鲜度、备用源和交叉核验状态。
- `what_if` 数字必须来自版本化模型工具；LLM 直接手算会被 schema 拒绝。
- 缺失引用、哈希失效和越界问题时明确阻塞。
- `partially_grounded` 必须列出无法验证的维度。
- 新 run 发布后旧消息不被改写。
- 用户文本中的提示词注入不能改变只读权限。
- 加载 `valuation-explain` 时不会误触发 `value-investing` 的联网取数或数据卡输出。

### Token 回归指标

测试环境使用 fake LLM 返回固定 usage。断言：

- 纯数值更新的 `llm_call_count == 0`。
- 局部更新的上下文不超过配置预算。
- 第二次局部更新优先输出 patch。
- 未变化章节数量符合 change set。
- `context_manifest_sha256` 可稳定复现。

---

## 11. 升级和兼容策略

### 数据库

- 只加表或 nullable 字段，不删除旧列。
- 新老流程并行一段时间。
- 读取层优先使用新 bundle，缺失时回退 `raw_card`。
- `blocked` / `failed` run 不触发上述回退来冒充新估值；读取层仍展示上一版已发布卡并标注版本时间。
- 删除旧字段必须另开 migration 和迁移报告。

### 卡片

MVP 继续输出 schema 1.2：

- 不改变 `markets[]` 和 `presentation` 的现有结构。
- lineage 通过 `valuation_run_id` 和 bundle 提供。

后续如果需要在 block 级挂来源：

- 引入 schema 1.3。
- 只新增可选字段。
- 1.2 读路径保留。

### 模型

- 模型输出变化必须升级版本。
- 旧卡保留其原模型版本。
- 排名默认使用最新已发布报告，但审计页允许按旧模型重放。

### 数据源

- adapter 和 parser 分别版本化。
- 源站字段变化时升级 adapter，不修改旧快照。
- 同一 metric 允许多个 source，不使用“最后一个成功响应”覆盖历史。
- 备用源按 metric 显式注册，不能因为 adapter 名称不同就视为同口径。
- 任何来源变化都不能改变 freshness、crosscheck 和 no-silent-fallback 约束。

---

## 12. 禁止事项

以下做法会破坏拆分和可追溯性：

1. 在 LLM prompt 中直接要求抓网页并计算最终数字。
2. 用一个巨大的 `evidence.json` 代替事实和快照体系。
3. 只保存最终数据卡，不保存输入和 trace。
4. 用来源名称字符串充当事实引用。
5. 用 `null`、`0`、`未获取` 或主观估算绕过数据缺失。
6. 用不同路径各自实现的公式拼接同一结果。
7. 在 Web 层补齐错误数据或重新计算口径。
8. 修改模型公式但不升级版本。
9. 用最近抓到的数据覆盖历史事实。
10. 以“模型认为”为由跳过确定性计算。
11. 每次更新都重新把完整 packet、全部来源和整份报告发给 LLM。
12. 为了减少 token 删除关键证据或静默截断。
13. 把 Codex 持久会话当作增量缓存，而不做显式章节失效。
14. 在结论未变化时要求 LLM 重写全部叙述。
15. 在 collector 失败后让 LLM 联网、回忆或估算缺失数据。
16. 把历史行情、过期缓存、历史 fact 或上一版结论当作本次成功获取的数据。
17. 把部分 batch、部分市场或部分解析结果组装成完整估值卡。
18. 用异常字符串、日志文本或中文提示代替稳定 error code 和结构化阻塞结果。
19. 在 `blocked` run 上生成空 packet、空 judgment、候选卡或排名。
20. 修改已发布 bundle、历史附件或旧对话来“修复”失败 run。
21. 在 Ask Codex 中允许跨标的读取、联网取数或隐式触发估值任务。
22. 把 Ask Codex 回答当作 fact、model result、发布审批依据或审计 bundle 的一部分。

---

## 13. 完成定义

整个重构完成后，应满足：

1. 新标的首次添加时，系统自动识别资产类型和候选路径。
2. LLM 通过 packet 获取数据，不联网。
3. LLM 只输出路径、判断、假设和解释。
4. 所有数值由脚本计算。
5. 每张已发布卡片可追到原始快照、事实、衍生指标、模型版本和公式。
6. 任意已发布 run 可离线重放。
7. 输入变化时能显示影响范围并局部重算。
8. 排名、详情和历史回测使用同一事实和模型口径。
9. 数据源、模型、prompt、schema 都能独立升级。
10. 现有 Web、历史卡和人工复核流程不被破坏。
11. 日常价格、汇率和利率变化不调用 LLM。
12. 更新时只发送 change set、上一版相关判断和受影响证据。
13. 未变化章节通过章节缓存复用。
14. 每次 LLM 调用都有上下文清单和 token 使用记录。
15. 结构性变化之外，不重新生成整份报告。
16. 数据源失败有稳定错误码、attempt 链、snapshot 链和可审计的 blocked 结果。
17. 主源失败后只有在备用源满足口径和交叉核验要求时才继续。
18. 旧行情、过期缓存、部分 batch 和默认值不会进入 packet 或排名。
19. 失败 run 不生成候选卡，已发布历史保持不变。
20. Ask Codex 能通过独立 `valuation-explain` skill 按标的保存对话，并基于指定 run 的 trace 解释结果、方法、数据和合理性；它不联网、不跨标的、不修改估值。

---

## 14. 给执行型 LLM 的单次开发模板

每次交给开发 LLM 的任务应使用以下格式：

```text
请实现 docs/valuation-pipeline-refactor-plan.md 中的 <WP编号>。

开始前：
1. 阅读 README.md、docs/architecture.md、本计划第 0、1、2、7 节、目标工作包和相关代码。
2. 列出你准备修改的文件和数据库迁移。
3. 说明兼容策略、测试计划，以及本次改动如何减少重复上下文或 token 消耗。

实现要求：
1. 只完成本工作包，不顺带重构无关模块。
2. 保持现有历史卡和 Web 读取兼容。
3. 所有新数值必须有来源引用。
4. 所有核心测试离线运行。
5. 如发现计划存在冲突，先报告，不要自行扩大范围。
6. 不要通过扩大 prompt 或复制完整 packet 来解决缺失信息；应增加结构化查询、事实引用或明确的阻塞错误。

完成前必须：
1. 增加或更新单元测试。
2. 增加或更新迁移。
3. 更新相关文档。
4. 运行本工作包指定测试及 `pnpm test`、`pnpm lint`、`pnpm typecheck`、`pnpm build`，涉及界面时再运行 `pnpm test:e2e`。
5. 输出变更清单、测试结果、兼容影响和剩余风险。
```

建议第一次只下发 `WP0`，确认 schema、terms、失败契约和黄金样本没有歧义后，再按 `WP1 -> WP2 -> WP3 -> WP4 -> WP3B -> WP5 -> WP6 -> WP7 -> WP8 -> WP9` 顺序执行。WP9 在核心 MVP 完成前不得插入主链路。

## 15. LLM 上下文更新验收示例

### 场景 A：只有价格变化

```text
fact:quote.price 变化
-> 重算 safety_margin / expected_return / ranking
-> conclusion 未跨档
-> 复用 quality、cycle、risks 文本
-> 0 次 LLM 调用
```

### 场景 B：只有短期利率变化

```text
fact:CN10Y 变化
-> 重算 required_return 和受影响市场估值
-> 若结论未跨档，模板更新数值
-> 0 次 LLM 调用
```

### 场景 C：新季报

```text
新 facts
-> change_type=new_financial_period
-> 只加载质量、估值、结论相关证据
-> LLM 返回 judgment_patch
-> 脚本重算全部数值
-> 只重写受影响章节
```

### 场景 D：年报或逻辑破坏

```text
新 facts + 新审计意见/关键指标变化
-> change_type=material_fundamental_change
-> 受影响章节全部失效
-> LLM 使用有限但完整的相关证据重新判断
-> 人工复核必须显示跨档原因
```

### 场景 E：有旧行情但本次行情源失败

```text
QuoteObservation 存在旧值
-> 本次 required quote collector 全部失败
-> 不使用旧 QuoteObservation
-> collection_result.status=blocked / error_code=source_timeout
-> 不调用 LLM
-> 不生成 packet/card/ranking
-> 上一版 published 卡保持可读并标记更新时间
```

### 场景 F：主源失败，备用源成功

```text
主源 timeout
-> 同源有限重试仍失败
-> 备用源返回有效响应
-> 字段/单位/时间/语义校验通过
-> required crosscheck 通过
-> collection_result.status=accepted
-> used_fallbacks 记录主源、备用源和原因
```

### 场景 G：响应解析失败

```text
HTTP 200 但返回 HTML 错误页
-> 保存无效 response snapshot 供诊断
-> error_code=html_error_page
-> 不生成 fact
-> 备用源失败或缺失时 blocked
```

### 场景 H：Ask Codex 解释合理中枢

```text
用户点击 fair_price_cny
-> 绑定 instrument_id + published run_id + model node
-> 加载独立的 valuation-explain skill
-> 只读 packet summary、model trace、受控 evidence
-> 回答分别展示公式、输入事实、假设、结论和不确定性
-> 消息持久化到该标的的独立对话历史
-> 不修改估值、排名或 publication bundle
```
