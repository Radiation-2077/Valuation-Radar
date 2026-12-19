<p align="center">
  <a href="./CODEX_SKILLS.md"><strong>简体中文</strong></a>
  &nbsp;|&nbsp;
  <a href="./en/CODEX_SKILLS.md">English</a>
</p>

# 可选 Codex Skills（手工离线研究）

估值雷达运行时不再调用 Codex，也不读取 `.codex/skills/`。以下两个版本化 Skill 仅保留给手工离线研究、抽样复核和开发对照：

| Skill | 路径 | 职责 |
|---|---|---|
| `value-investing` | `.codex/skills/value-investing/` | 检索证据、估值、生成并校验 schema 1.2 数据卡 |
| `investment-ranking` | `.codex/skills/investment-ranking/` | 读取数据卡，生成三套风险偏好的离线排序 JSON |

Codex 的官方 Skill 说明见 <https://developers.openai.com/codex/skills>。本文只说明手工使用 Codex 时如何找到这两个 Skill；部署和使用 Web 应用本身不需要它们。

> **适用范围：** 当前主要开发和验证目标是 A 股市场与 Linux。AI 估值逻辑本身不挑市场；非 A 股市场及非 Linux 环境尚未经过测试，请自行验证并承担风险。项目基于长线价值投资逻辑，强调以合理或便宜的价格买入好公司并长期持有，不适合短线投机使用。

## 1. 项目级 Skill

两个 Skill 已经随仓库放在 `.codex/skills/`，不需要在仓库内重复安装。直接在仓库根目录使用 Codex，或在仓库内打开 Codex，就可以读取它们。

Codex 的入口文件必须命名为 `SKILL.md`，目录名与 frontmatter 里的 `name` 保持一致。正常情况下不需要修改 `$CODEX_HOME`。

## 2. 安装到当前开发账户

如果希望在任意目录手工调用 Codex，可以把仓库中的两个 Skill 链接到当前开发账户的全局目录：

```bash
mkdir -p "$HOME/.codex/skills"

ln -sfn "$PWD/.codex/skills/value-investing" \
  "$HOME/.codex/skills/value-investing"
ln -sfn "$PWD/.codex/skills/investment-ranking" \
  "$HOME/.codex/skills/investment-ranking"
```

命令必须在仓库根目录执行，`$PWD` 会展开为当前仓库路径。如果目标位置已经有真实目录而不是符号链接，`ln` 会安全失败；先人工确认并移走旧目录，再重新执行。

符号链接的好处是切换分支或 `git pull` 后立即使用仓库里的新版本，不需要重复复制。

两个 Skill 应一起安装。`investment-ranking` 通过相邻的 `value-investing` 目录加载 schema 和校验脚本；只安装其中一个会导致离线排序或校验路径失败。

## 3. 手工运行准备

Codex CLI 的安装方式以官方文档为准：<https://developers.openai.com/codex/>。

```bash
codex --version
codex login
codex login status
```

手工调用时使用当前账户的 Codex 登录态。不要把 `$CODEX_HOME`、`auth.json`、shell 历史或导出令牌写入仓库和日志。Web 应用不使用 Codex 登录态，也不需要 `CODEX_BINARY` 配置。

## 4. 验证安装

```bash
test -f "$PWD/.codex/skills/value-investing/SKILL.md"
test -f "$PWD/.codex/skills/investment-ranking/SKILL.md"
test -f "$HOME/.codex/skills/value-investing/SKILL.md"
test -f "$HOME/.codex/skills/investment-ranking/SKILL.md"
```

项目的 schema 校验脚本依赖 `.venv` 中的 `jsonschema`，正式 Schema 位于 `schemas/value-investing/card-v1.2.schema.json`：

```bash
node scripts/python.mjs .codex/skills/value-investing/scripts/scorecard.py list \
  --dir schemas/value-investing/examples
```

预期能看到 `card-v1.2.example.json`。然后在 Codex 中显式调用一次：

```text
请使用 $value-investing 对测试标的做一次完整估值，并输出 schema 1.2 数据卡。
```

后端任务不会读取或调用 `value-investing`；本 Skill 只影响手工 Codex 对话。

## 5. 修改 Skill

| 修改内容 | 文件 |
|---|---|
| 触发描述、主流程、硬性输出规则 | `SKILL.md` |
| 正式数据卡 Schema | `schemas/value-investing/card-v1.2.schema.json` |
| presentation 契约与参考资料 | `references/` |
| 校验、评分、缓存脚本 | `scripts/` |
| 展示名和默认提示 | `agents/openai.yaml` |

修改 `SKILL.md` 或 `references/` 后无需重新编译。使用符号链接安装时会直接读取新文件。

Skill 与 Web 后端共同消费 `schemas/value-investing/card-v1.2.schema.json`。修改 schema、评分字段或展示区块时，必须同步运行：

```bash
pnpm test:api
pnpm test:web
pnpm typecheck
```

候选卡通过 Python 校验、来源谱系和 publication bundle 复核后直接发布。系统的确定性校验负责完整性与可追溯性，不替代投资判断。

## 6. 常见问题

| 现象 | 排查 |
|---|---|
| `Not logged in` | 执行 `codex login`，再运行 `codex login status` |
| 找不到 `$value-investing` | 检查 `$HOME/.codex/skills`、`SKILL.md` 文件名和 frontmatter |
| 只找到 value-investing | 同时安装 `investment-ranking`，保持两个目录相邻 |
| 分支切换后 Skill 未更新 | 确认全局位置是指向当前仓库的符号链接 |
| Skill 脚本报缺少 `jsonschema` | 使用 `node scripts/python.mjs`，并重新执行 `pnpm run bootstrap` |
| Codex 无网络 | 检查代理、DNS、CA；先访问 `https://qt.gtimg.cn/q=sh600941` |

Skill 可以发现并读取文件，也可能按照其流程联网取证。只安装经过审查的 Skill，并保持 Codex 的 `workspace-write` 沙箱。
