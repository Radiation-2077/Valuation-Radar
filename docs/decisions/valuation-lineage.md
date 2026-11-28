# ADR：估值数据链路边界与失败契约

- 状态：Accepted for WP0
- 日期：2026-11-28
- 范围：`valuation-web` 估值链路重构
- 相关计划：[valuation-pipeline-refactor-plan.md](../valuation-pipeline-refactor-plan.md)

## 背景

现有估值链路由 Codex 联网取数、判断、计算并生成整个数据卡。最终卡片和 `ai_runs` 有一定审计信息，但无法完整还原：

- 每个数字来自哪个外部响应和 parser；
- 一次采集失败了哪些来源、重试过几次；
- 本次是否使用了备用源；
- 哪些失败是数据源问题，哪些是程序问题；
- 模型输入、代码版本、输出和计算节点；
- 为什么某次增量更新调用了或没有调用 LLM。

本次 ADR 只冻结边界和契约，不改变现有运行链。

## 决策

### 1. 数据、计算和展示分层

```text
source_fetch_attempt
  -> source_snapshot
  -> fact_observation
  -> derived_metric
  -> valuation_packet
  -> llm_judgment
  -> model_result / calculation_trace
  -> card
  -> publication_bundle
```

`valuation_packet`、`model_result/trace` 和 `card` 是三个独立接口。

- packet 固化模型输入。
- model result 保存确定性结果。
- card 只负责现有 Web 展示和排名兼容。

LLM 不能写确定性估值数字。

### 2. 请求与快照分开记录

每次网络或文件抓取尝试创建 `source_fetch_attempt`，包括重试、换源、超时、非 2xx、空响应和解析失败。

只要收到响应字节，就按内容哈希保存 `source_snapshot`，即使响应无效。无效快照可用于诊断和 parser 回归，但不能被 fact 引用。

连接失败可以没有 snapshot，但不能伪造空 snapshot。

### 3. 单标的估值必须原子完成

单标的 valuation run 的 required facts 必须同时通过：

- 获取；
- 内容存在性；
- MIME 和编码；
- response envelope；
- 必需 symbol/记录完整性；
- 字段、类型、单位；
- 时间和 freshness；
- 语义校验；
- 交叉核验；
- 快照完整性。

任一必需条件失败：

```text
collection_result=blocked
run_manifest.status=blocked
job_runs.status=blocked
```

此时不得生成 packet、候选卡、新排名或 publication bundle。上一版已发布卡保持可读。

全市场行情刷新可以保存部分成功数据并标记 `partial`。除非 coverage policy 明确允许，否则不发布混合新旧价格的排名。

### 4. 不允许静默降级

允许：

- transient 错误有限重试；
- 主源失败后使用已批准、同口径备用源；
- 使用未过期且 policy 允许的宏观缓存；
- 复用仍符合 freshness policy 的已验证财务事实。

禁止：

- 使用历史行情替代本次行情；
- 使用过期缓存；
- 用 `null`、`0` 或“未获取”补缺；
- 用部分 batch 充当完整 batch；
- 用默认利率、默认质量分或主观估算补缺；
- collector 失败后让 LLM 联网补数；
- 自动裁决两个有效来源的冲突。

### 5. 数据源故障与程序故障分开

数据源故障：

- `network_unavailable`
- `source_timeout`
- `http_4xx`
- `http_5xx`
- `rate_limited`
- `empty_response`
- `html_error_page`
- `content_decode_error`
- `response_schema_changed`
- `response_too_large`

这些错误可以按策略重试或换源。

程序/部署故障：

- `adapter_unavailable`
- 确定性 `adapter_execution_error`
- `adapter_output_contract_error`
- `snapshot_integrity_error`

这些错误默认进入 `failed`，不能用备用源长期掩盖。只有显式允许且备用 adapter 独立健康时，临时执行故障才可以换源，并在 collection result 中记录 warning。

### 6. 快照体积和保留

每次 collector 必须配置：

- `max_response_bytes`
- `max_decompressed_bytes`
- `max_total_run_snapshot_bytes`
- `snapshot_snippet_bytes`
- `snapshot_retention_days`

限制必须在流式读取时执行。超限后不得完整读入内存，不得截断后作为有效快照解析。

已发布 bundle 引用的快照优先于普通 retention。GC 只能清理未被已发布 run 引用的孤儿内容和超过审计期的失败证据。

### 7. `available_at` 不能伪造

- 有官方发布时间或通知日期时使用该时间。
- 只有数据日期时，默认使用首次成功抓取时间，并记录 `available_at_basis=fetched_at`。
- 无法可靠推导时，可服务当前估值，但必须标记 `backtest_eligible=false`。

不能为了“方便回测”把报告期末直接当成当时已知时间。

### 8. 变更检测分两阶段

`change_set.pre_model.json`：

- 比较 packet 和上一发布 bundle；
- 决定 `requires_judgment_llm`；
- `requires_narrative_refresh` 必须为 `null`。

`change_set.json`：

- 在模型执行后生成；
- 根据实际 model results 决定 `requires_narrative_refresh`；
- 两个 flag 都是布尔值；
- 不得原地修改 pre-model 文件。

纯价格或汇率变化默认不调用 judgment LLM。模型结果跨档时才重写结论和风险叙述。

### 9. 发布包必须可验证

成功候选 bundle 逐文件记录：

- 规范化相对路径；
- 字节数；
- SHA-256。

所有 JSON 使用 UTF-8、排序 key、稳定分隔符和单个结尾换行。`bundle_sha256` 由规范化 manifest 计算。

审批和 replay 都必须：

1. 重算逐文件 hash；
2. 校验路径不越界；
3. 校验 bundle hash；
4. 校验快照文件和引用完整；
5. 校验 card 与 model results 一致。

### 10. Ask Codex 是后续独立能力

Ask Codex 使用独立 `valuation-explain` skill，只读已发布 run。

它不属于 publication bundle，不能修改估值，也不能作为 fact 或 model result。每个对话和消息按标的隔离，并绑定当时 run 和 skill version。

## 状态转换

```text
initialized
  -> collecting
      -> blocked
      -> normalizing
          -> blocked
          -> building_packet
              -> blocked
              -> awaiting_llm? -> running_models
              -> running_models
                  -> failed
                  -> awaiting_review
                      -> cancelled
                      -> published
```

- `blocked`：外部证据不足、过期、冲突或解析不符合契约。
- `failed`：程序、数据库、文件系统或内部一致性错误。
- `cancelled`：用户取消。
- `partial`：仅批处理刷新使用。

## 实施顺序

```text
WP0 冻结契约和样本
-> WP1 attempt/snapshot/retry/fallback/limits
-> WP2 facts/parser/crosscheck
-> WP3 packet/quality gate
-> WP4 deterministic models
-> WP3B change detection/context/section cache
-> WP5 LLM judgment
-> WP6 card/bundle
-> WP7 replay/blocked diagnosis
-> WP8 audit UI/backtest
-> WP9 valuation-explain and Ask Codex
```

## 兼容性

- 不删除历史 card 字段。
- 不改变现有 schema 1.0/1.1/1.2 读路径。
- 新数据库列必须通过 Alembic 添加。
- 读取层优先使用新 bundle；缺失时继续读 `raw_card`。
- 失败 run 不触发旧卡伪装成新结果。

## 已知限制

1. 当前仓库缺少金融、周期、ETF 的真实黄金数据卡，WP0 使用显式 `fixture_provenance=synthetic` 的合成 fixture。
2. 招商银行数据探测显示部分东方财富季报行缺少扣非 EPS，WP2 前必须决定可选字段或替代来源。
3. 当前只确认东方财富一个 ROE 来源；若某个 metric policy 要求双源，必须补充独立核验来源或显式阻塞。
4. Ask Codex 的语义正确性不能只靠 JSON Schema 保证，WP9 需要固定问题集和人工评估。
5. `valuation-explain` 的 skill 隔离需要在 WP9 开工前做独立运行时验证。
