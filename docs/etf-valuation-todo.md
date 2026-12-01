# ETF 新估值链 TODO

ETF 暂不在 `new` 模式开放，worker/CLI 会返回 `unsupported_path`。当前阻塞不是接口不可用，而是缺少与卡片契约一致的完整、可追溯数据链。

## 数据来源

- [ ] 建立基金代码到跟踪指数的显式映射，首期支持 `513090 -> 930709`。
- [ ] 保存中证指数 `index-details-data` 原始响应，提取官方权重、样本列表和估值文件地址。
- [ ] 解析 `930709closeweight.xls`，保存权重日期、前十大成分代码和权重。
- [ ] 批量获取腾讯港股成分 PB，保存原始响应和字段版本。
- [ ] 获取东方财富基金净值，校验净值日期与 ETF 价格日期一致。
- [ ] 使用官方 `index-perf` 历史 PE 序列生成指数 PE 分位，不使用当前成分 PB 虚构历史 PB 分位。

## 模型与契约

- [ ] 卡片分位字段区分 `pe_percentile` 与 `pb_percentile`，明确 dashboard 当前使用哪一种口径。
- [ ] 新模型计划器支持 `index_percentile`。
- [ ] 新模型计划器支持 `constituent_pb_harmonic`，检查覆盖率、权重与 PB 日期。
- [ ] 新模型计划器支持 `nav_premium_discount`，区分净值折溢价和底层 PB。
- [ ] publication bundle 写入权重、成分 PB、净值和指数历史来源快照。

## 历史分位

- [ ] 评估能否取得历史成分权重。
- [ ] 若无法取得，必须明确限制为“指数 PE 分位”，不得把当前篮子重建值命名为历史 PB 分位。
- [ ] ETF 的 `backtest_eligible`、`available_at_basis` 和 `warning` 必须反映该限制。

## 验证

- [ ] 黄金样本覆盖：正常 ETF、缺权重、缺成分 PB、净值日期不一致、成分冲突、权重覆盖不足。
- [ ] 真实 `513090` 试点完成 packet、judgment、模型、卡片和 bundle replay。
