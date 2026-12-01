# 估值链路重构：LLM 开发交接简版

完整计划见 [valuation-pipeline-refactor-plan.md](./valuation-pipeline-refactor-plan.md)。开发 LLM 默认只读本文件和目标 WP 对应章节，不要每次加载整份长文档。

## 任务目标

把现有“Codex 联网取数、计算并生成整张卡片”的流程，拆成：

```text
数据适配器 -> attempt/原始快照 -> collection_result
-> 标准事实 -> 衍生指标
-> 压缩 valuation packet
-> LLM 判断/假设
-> 确定性模型计算
-> 受影响的卡片章节
-> 人工复核和发布
```

最终要实现：拆分、复用、可追溯、低 token 更新。

## 先读什么

通用约束：

1. `README.md`
2. `docs/architecture.md`
3. 本文件
4. 完整计划中的第 0、1、2、7 节和目标 WP

然后只读目标 WP 涉及的代码和测试。不要为完成 WP0 加载模型层、前端层或全部历史卡片。

## 不可违反的约束

1. LLM 不负责原始事实和确定性估值算术。
2. LLM 不联网；数据由 collector 获取。
3. LLM 首次分析输出 `llm_judgment`，增量分析输出 `llm_judgment_patch`。
4. 所有数值必须能追到 `fact_id`、`metric_id`、`assumption` 或公式节点。
5. 所有外部数据必须有不可变 source snapshot。
6. 模型是版本化 Python 函数，不允许运行时任意表达式或任意代码。
7. 新数据库字段必须走 Alembic，不删除历史兼容字段。
8. 保持现有 Web、排名、schema 1.2 历史卡可读。
9. 数据获取、解析、时效或交叉核验失败时必须阻塞，不能让 LLM 联网或使用旧值补数。
10. 单标的估值 run 必须原子完成；部分成功不能组装成候选卡。
11. 失败必须使用稳定错误码和 `blocked` / `failed` / `partial` 状态；不得只保存异常字符串。
12. `blocked` run 不生成 packet、候选卡、新排名或 publication bundle，上一版已发布内容保持不变。

## 低 token 更新规则

### 不调用 LLM

以下情况由脚本重算：

- 现价变化
- 汇率变化
- 短期无风险利率变化
- 排名重算
- 模板数值替换
- 模型版本升级但结论未跨档

### 增量调用 LLM

只提供：

- `run_brief`
- `valuation_packet_summary`
- `change_set`
- 上一版相关 judgment
- 受影响章节的证据片段

不提供：

- 完整 packet
- 全部历史报告
- 未变化章节正文
- 全量原始快照

LLM 输出 patch，脚本只更新受影响章节。

### 数据获取失败

兜底只允许：

- 对超时、连接错误、429、5xx 做有限次同源重试。
- 主源失败后换到已批准、同口径的备用源。
- 使用未过期且策略允许复用的已验证事实或宏观缓存。

以下情况一律阻塞：

- 本次行情失败但数据库存在旧行情。
- 过期缓存、旧财务事实超出 freshness policy。
- HTTP 200 空响应、HTML 错误页、编码失败或字段位置变化。
- 必需 symbol 缺失、批次不完整或字段口径无法判断。
- 必需交叉核验缺失，或两个有效来源冲突。
- 快照缺失、哈希不符或数据库/文件系统不一致。

阻塞发生在数据准备阶段，不调用 LLM，也不生成部分 packet。详细规则见完整计划第 2.7、4、7.6 节。

数据源故障和采集程序故障必须区分：超时、限流、空响应和源站 schema 漂移可有限重试/换源；缺依赖、确定性代码异常或 adapter 输出契约不成立属于系统故障，默认 `failed`，不能用备用源长期掩盖。

### 结构性更新

只有新一年报、财务重述、分类变化、审计或核心逻辑变化时，才扩大上下文并重做更多章节。

### Ask Codex 预留

后续增加一个面向普通用户的“问 Codex”窗口，用于解释某个结果、公式、假设、数据质量或风险。用户问题开放，无法只靠固定前端说明块覆盖，因此预留独立 `valuation-explain` skill。该能力不进入核心 MVP：

- 每个对话绑定单个标的和一个已发布估值 run。
- 用户可点击公平价、安全边际、公式、假设或风险块发起解释。
- Codex 只加载解释 skill，不加载会联网取数的 `value-investing` 生产 skill。
- 解释 skill 只读该标的的 packet summary、model trace 和受控 evidence，不联网、不跨标的、不修改估值。
- 回答必须区分事实、假设、公式、模型判断和不确定性，并返回引用。
- 支持结果追踪、方法解释、数据质量、假设复核和合理性分析。
- what-if 数字必须由版本化模型工具计算，LLM 不得自行手算 fair price、安全边际或收益。
- 对话与消息按标的独立保存；新估值发布后旧对话保持不变，只提示版本关系。
- 对话不属于 publication bundle，也不能作为 fact、model result 或发布审批依据。

解释输出使用独立的 `explanation_v1`，其中 `grounding_status` 区分 `fully_grounded`、`partially_grounded` 和 `blocked`。完整约束见计划第 4.12 节和 WP9。

## 数据结构优先级

第一批需要冻结的契约：

- `source_fetch_attempt_v1`
- `source_snapshot_v1`
- `fact_observation_v1`
- `collection_result_v1`
- `metric_collection_policy_v1`
- `run_manifest_v1`
- `validation_report_v1`
- `valuation_packet_v1`
- `valuation_packet_summary_v1`
- `change_set_v1`
- `context_manifest_v1`
- `llm_judgment_v1`
- `llm_judgment_patch_v1`
- `llm_task_blocked_v1`
- `llm_task_result_v1`
- `model_result_v1`
- `calculation_trace_v1`
- `publication_bundle_v1`

第一批需要实现的模块：

```text
apps/api/app/data/
  artifacts.py
  attempts.py
  collection.py
  errors.py
  policies.py
  collectors/
  normalizers/
  packet/

apps/api/app/valuation/
  registry.py
  engine.py
  card_builder.py
  models/

apps/api/app/llm/
  change_detector.py
  context.py
  section_cache.py
  judgment.py
  narrative.py
  usage.py

# WP9 才实现
apps/api/app/ask_codex/
  contracts.py
  service.py
  store.py
  executor.py

# WP9 才实现
.codex/skills/valuation-explain/
  SKILL.md
  references/
    explanation-patterns.md
    evidence-query.md
    explanation-v1.schema.json
```

## 工作包顺序

1. WP0：schema 和黄金样本
2. WP1：请求审计、原始快照、重试与换源
3. WP2：标准事实
4. WP3：衍生指标和压缩 packet
5. WP4：确定性模型引擎
6. WP3B：change set、上下文和章节缓存
7. WP5：LLM 判断与 patch
8. WP6：卡片组装和发布包
9. WP7：replay、局部重算和 token 审计
10. WP8：审计 UI 和回测
11. WP9：按标的保存的 Ask Codex 解释窗口（后续）

一次只实现一个 WP。

## 单次开发指令模板

```text
请实现 docs/valuation-pipeline-refactor-plan.md 中的 <WP编号>。

读取范围：
- README.md
- docs/architecture.md
- docs/valuation-refactor-llm-brief.md
- 完整计划第 0、1、2、7 节
- <WP编号> 对应章节
- 目标 WP 直接涉及的代码和测试

开始前先报告：
1. 修改文件
2. 数据库迁移
3. 兼容策略
4. 新增测试
5. 本次改动如何减少重复上下文或 token 消耗

实现要求：
- 只完成当前 WP。
- 保持历史卡和现有 Web 兼容。
- 所有新数值必须有来源引用。
- 核心测试离线运行。
- 不复制完整 packet 到 prompt。
- 不以扩大上下文解决信息不足；应增加按需查询或返回明确阻塞错误。

完成前：
1. 更新测试和文档。
2. 运行当前 WP 测试。
3. 运行 pnpm test、pnpm lint、pnpm typecheck、pnpm build。
4. 涉及界面时运行 pnpm test:e2e。
5. 报告变更、测试结果、兼容影响、token 影响和剩余风险。
```

## 当前第一步

只做 WP0。WP0 不改变现有运行链，只冻结 schema、术语、失败决策树和黄金 fixture。WP0 必须包含至少一个“有历史行情但本次取数失败”的阻塞样本，以及一个“主源失败、备用源成功且交叉核验通过”的允许样本。WP0 评审通过后再做 WP1。
