# 系统架构

> 项目只保留一套估值实现。旧的 Codex 卡片生成链、legacy 导入、shadow 审计链和对应兼容分支均已移除。

## 运行单元

| 进程 | 职责 |
|---|---|
| `web` | Vue 3 单页应用，展示排名、估值详情、任务和发布状态 |
| `api` | FastAPI，负责查询、任务投递和问 Codex 对话 |
| `scheduler` | 按交易日历创建幂等更新任务 |
| `worker` | 执行行情刷新、资料更新和估值任务 |

开发环境由根目录 `pnpm dev` 启动四个进程。API 默认监听 `127.0.0.1:8000`，前端默认监听 `127.0.0.1:5173`。

## 数据边界

```text
运行时事实源
  storage/app.db

不可变产物
  storage/source_snapshots/   原始响应，按 SHA-256 寻址
  storage/runs/               publication bundle
  storage/valuation_work/     估值过程中的临时产物
  storage/explanations/       问 Codex 上下文和输出
```

数据库是查询事实源。估值结果只有在完整 publication bundle 校验通过后，才会原子创建 `published` 报告和 run，并同步更新标的资料与排名。

## 数据更新

`instrument_data_refresh` 只采集和写入数据，不创建估值候选：

1. 更新行情。
2. 更新财务报表、分红、估值历史、港股 PB 历史和银行公告。
3. 更新宏观利率与汇率。
4. 记录 attempt、原始 snapshot、错误码和来源状态。
5. 不运行 judgment、模型、卡片或排名。

## 估值任务

`valuation_refresh` 只执行一套链路：

1. 从已入库数据构建 quality-gated valuation packet。
2. 与上一版已发布 run 比较输入和模型变化。
3. 需要时运行无网络 judgment；否则复用同一 packet 的有效 judgment。
4. 运行分析模型和确定性市场模型。
5. 组装 schema 1.2、presentation 2.0 卡片。
6. 校验 packet、judgment、模型、trace、卡片和来源快照。
7. 写入并复核 publication bundle。
8. 在同一事务中发布报告与 run、更新标的资料并重算排名。

数据阻塞、模型阻塞、卡片阻塞或发布包校验失败只保留本次运行诊断，不修改排名。

## 模型与卡片

`apps/api/app/valuation/registry.py` 是模型、公式版本、输入要求、输出字段和展示 LaTeX 的唯一注册表。模型由显式 Python 函数执行，不接受 LLM 生成的代码。

卡片只接受 schema `1.2`、presentation `2.0`，以及可追溯的 packet、judgment、model result 和 calculation trace。旧 schema 和旧 presentation 不兼容。

当前已实现五类股票估值档案：

| 路径 | 默认模型 | 质量模板 |
|---|---|---|
| 银行 | PB-ROE | 银行五维 |
| 券商 | PB-ROE | 券商五维 |
| 保险 | 有 EV 时 P/EV，否则 PB-ROE | 保险五维 |
| 周期 | 正常化 PE / EV-EBITDA | 周期五维 |
| 稳定 | Gordon / PEG | 稳定五维 |

ETF 仍由 worker 明确阻塞为 `unsupported_path`。

## 必要回报率

市场必要回报率只使用 `required_return_a`、`h_share_premium` 和 `required_return_h`。A 股基线按资产类型区分：银行为 11.5%，非银金融、稳定型和周期型为 9.0%；H 股市场溢价为 1.0%，H 股必要回报率必须等于两者之和。旧字段 `required_return` 不参与模型、校验或解释。

上述必要回报率是显式市场假设，不是财报事实，也不是逐项 CAPM 精算结果。问 Codex 必须说明它是计算值还是假设、记录的选择依据、是否只是保守基线或行业典型值，以及它作为 PB-ROE 中的 `r` 如何影响结果。

## 问 Codex

问 Codex 使用 `.codex/skills/valuation-explain`，只读取当前已发布 run 的冻结证据。执行环境禁用网络。

上下文会默认选择主模型及其节点，自动展开模型 `input_refs`、assumption 的 `evidence_refs`，并把 macro/quote 引用解析成可读指标和值。审计引用仍保留，但正文不得出现内部 ID。

回答必须先直接回答问题，再给必要依据。简单问题使用短段回答；只有用户询问“合理吗/可靠吗”时才输出合理性检查。`refs` 只作为隐藏审计字段，正文禁止出现 `fact:`、`model:`、`assumption:`、`context` 等实现名称。无确定性 simulation 的 what-if 计算不受支持。

## 运行时重置

数据库和 `storage/` 下的历史测试数据可以删除后重建：

```bash
pnpm db:migrate
```

迁移会从空库创建当前所需表结构。旧数据库不迁移，也不做兼容回填。
