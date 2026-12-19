<p align="center">
  <a href="./deployment.md"><strong>简体中文</strong></a>
  &nbsp;|&nbsp;
  <a href="./en/deployment.md">English</a>
</p>

# 部署指南

本文面向第一次安装和使用估值雷达的用户。只需按顺序复制命令、在浏览器中完成配置，不需要先理解代码结构。

> 当前版本定位为本机或可信内网使用，不提供面向公网的生产部署方案。应用程序没有内置账号和权限系统，请不要直接暴露到公网。

## 1. 准备清单

| 项目 | 要求 | 用途 |
|---|---|---|
| 操作系统 | Linux、macOS；Windows 建议使用 WSL2 | 运行服务 |
| Python | 3.12 或更高版本 | 后端、数据采集和估值模型 |
| Node.js | 22 或更高版本，推荐 22 LTS | Web 界面和项目命令 |
| pnpm | 11.10.0 | 统一安装和启动项目 |
| Git | 近期版本 | 下载和更新代码 |
| DeepSeek API Token | 需要账户余额和模型权限 | 估值判断与问 AI |
| 磁盘空间 | 建议至少预留 2 GB | 数据库、快照和估值产物 |
| 网络 | 可访问 DeepSeek、行情和财务公开数据源 | 更新数据与调用模型 |

不需要单独安装数据库，项目使用 Python 自带的 SQLite。

## 2. 安装基础软件

已经是 Linux/macOS 开发者环境或已安装上述软件时，可以直接跳到第 3 步。

### Ubuntu 或 WSL2

Windows 用户建议先打开 PowerShell 安装 WSL2：

```powershell
wsl --install -d Ubuntu-24.04
```

安装完成后，从开始菜单打开 Ubuntu 终端。以下命令都应在 Ubuntu 终端中执行，而不是 Windows PowerShell。

```bash
sudo apt update
sudo apt install -y git python3.12 python3.12-venv curl

curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt install -y nodejs

corepack enable
corepack prepare pnpm@11.10.0 --activate
```

如果 `corepack enable` 没有权限，可以使用：

```bash
sudo npm install --global pnpm@11.10.0
```

检查版本：

```bash
python3 --version
node --version
pnpm --version
```

应当看到 Python 3.12+、Node.js 22+ 和 pnpm 11.10.0。

### macOS

使用 Homebrew 安装基础软件：

```bash
brew install git python@3.12 node

corepack enable
corepack prepare pnpm@11.10.0 --activate
```

检查版本：

```bash
python3.12 --version
node --version
pnpm --version
```

## 3. 下载并初始化项目

把下面的仓库地址替换为你的实际地址：

```bash
git clone <repository-url>
cd valuation-web
```

执行一次性初始化：

```bash
pnpm run bootstrap
```

这条命令会自动：

1. 在缺少 `.env` 时从示例文件创建配置；
2. 创建独立 Python 环境 `.venv`；
3. 安装后端和前端依赖；
4. 创建 `storage/` 运行目录；
5. 初始化或升级 SQLite 数据库。

看到 `Bootstrap complete` 即表示初始化完成。重复执行也是安全的。

## 4. 启动服务

在项目目录执行：

```bash
pnpm dev
```

该命令会同时启动：

| 服务 | 地址或作用 |
|---|---|
| Web 页面 | <http://127.0.0.1:5173> |
| API | <http://127.0.0.1:8000> |
| API 文档 | <http://127.0.0.1:8000/docs> |
| worker | 执行资料更新、估值等后台任务 |
| scheduler | 按交易日和设定时间创建更新任务 |

在浏览器打开 <http://127.0.0.1:5173>。按 `Ctrl+C` 会同时停止全部服务。

> 不要只启动 `pnpm dev:web`。没有 worker 时，资料更新和估值任务会一直停留在排队状态。

## 5. 配置 DeepSeek

打开 Web 页面，进入“更新中心”，找到“DeepSeek API 直连”：

1. 粘贴 DeepSeek API Token；
2. 选择问 AI 使用的聊天模型；
3. 选择估值判断使用的模型；
4. 点击保存。

默认支持 `deepseek-flash` 和 `deepseek-v4-pro`。估值判断和问 AI 共用一个 Token，但两个模型可以独立选择。

配置特点：

- Token 保存在本机 `storage/private/deepseek.json`，不会进入 Git；
- 页面和接口只显示脱敏尾号；
- 在更新中心修改后立即生效，不需要重启服务；
- 未配置 Token 时，需要重新判断的估值会明确失败，不会回退到其他 CLI；
- 深度思考和联网搜索由 DeepSeek 服务端执行，是否可用取决于账户权限和服务条款。

也可以通过项目根目录的 `.env` 提前配置：

```dotenv
DEEPSEEK_MODEL=deepseek-flash
DEEPSEEK_JUDGMENT_MODEL=deepseek-flash
DEEPSEEK_API_KEY=
```

更新中心中的配置优先于 `.env`。修改 `.env` 后需要重启 `pnpm dev`。

## 6. 完成第一次估值

1. 在首页点击“添加标的并请求 AI 估值”。
2. 输入公司名称，例如“贵州茅台”；证券代码可以留空，也可以填写 `600519.SH` 或 `600519.SH,03968.HK`。
3. 点击“添加并开始估值”。
4. 系统会创建资料更新和估值任务，在“更新中心”显示进度。
5. 任务成功后，估值详情和排名会自动更新。

第一次使用需要等待资料采集和 DeepSeek 判断，通常需要一到数分钟。进度和阶段可在“更新中心”查看。

### 任务状态怎么看

| 状态 | 含义 | 建议 |
|---|---|---|
| `succeeded` | 本次任务成功 | 直接查看报告和排名 |
| `partial` | 部分来源未更新 | 打开详情查看失败来源；正式估值仍会单独判断是否满足条件 |
| `blocked` | 必需数据不足、过期、冲突或判断未通过校验 | 本次不发布，旧报告保持有效；查看具体原因后重新开始 |
| `failed` | 程序、网络或运行环境错误 | 查看错误详情，确认服务与网络后重试 |
| `interrupted` | 服务重启等原因导致执行中断 | 在任务详情点击“重新开始” |

## 7. 查看估值与证据链

在估值详情中可以查看：

- 当前价格、合理区间和安全边际；
- 质量评分、风险提示、预期收益和仓位计划；
- A/H 跨市场对照；
- “依据与计算过程”：数据来源、财务事实、假设、模型公式和计算节点；
- “问 AI”：围绕当前报告继续提问。

最新行情只更新当前安全边际和排名，不会修改历史报告中已经冻结的合理价值依据。

## 8. 自动更新

在“更新中心”可以设置：

- 是否启用自动更新；
- 更新频率、执行时间和交易市场日历；
- 更新范围；
- 重新估值策略。

自动任务需要 worker 和 scheduler 都在运行。使用 `pnpm dev` 时会自动启动两者。

## 9. 备份、停止与升级

### 停止服务

在运行 `pnpm dev` 的终端按 `Ctrl+C`。数据库和已发布结果会保留在 `storage/` 中，下次执行 `pnpm dev` 会继续使用。

### 备份

建议先停止服务，再复制整个 `storage/` 文件夹到安全位置。这样可以同时保留：

- `storage/app.db`：标的、报告、排名和任务；
- `storage/source_snapshots/`：原始数据快照；
- `storage/runs/` 和 `storage/valuation_work/`：估值产物；
- `storage/private/`：DeepSeek Token，请按敏感文件保管。

如果系统已经安装 `sqlite3` 命令行工具，也可以在服务运行时备份数据库：

```bash
mkdir -p storage/backups
sqlite3 storage/app.db ".backup storage/backups/app-$(date +%Y%m%d-%H%M%S).db"
```

### 升级

更新代码后重新执行初始化并启动：

```bash
git pull
pnpm run bootstrap
pnpm dev
```

`bootstrap` 会重新安装锁定依赖并执行数据库迁移，已有的 `.env` 和 `storage/` 不会被删除。

## 10. 网络访问与安全

- Web 页面默认允许同一局域网通过本机 IP 访问；API 只监听 `127.0.0.1`，由 Web 服务在本机转发。
- 只建议在本机或可信内网使用，不要配置公网端口转发。
- 不要把 `.env`、`storage/private/`、数据库或运行快照上传到公开仓库。
- 更新中心里的 Token 输入框不会回显完整密钥；如怀疑泄露，请立即在 DeepSeek 控制台撤销并重新保存。
- 使用第三方行情和财务数据前，请自行确认其许可、频率限制和使用条款。

## 11. 常见问题

| 现象 | 处理方法 |
|---|---|
| `pnpm: command not found` | 执行 `corepack enable && corepack prepare pnpm@11.10.0 --activate`，或运行 `npm install -g pnpm@11.10.0` |
| `bootstrap` 提示找不到 Python 3.12 | 安装 Python 3.12，或设置 `PYTHON=/实际路径/python3.12 pnpm run bootstrap` |
| 页面打不开 | 确认运行 `pnpm dev` 的终端仍在运行，并访问 <http://127.0.0.1:5173> |
| 页面提示 API 不可用 | 访问 <http://127.0.0.1:8000/health>，正常应返回 `{"status":"ok",...}` |
| 任务一直排队 | 检查 `pnpm dev` 是否启动了 worker；只运行 Web 不够 |
| DeepSeek 返回 401/403 | 在更新中心重新保存 Token，并检查账户余额、模型权限和服务状态 |
| 估值显示 `blocked` | 打开任务详情查看缺失数据、来源冲突或校验错误；确认后点击“重新开始” |
| 新安装后没有排名 | 这是正常状态，先在首页添加一个标的并等待首次估值完成 |
| 5173 或 8000 端口被占用 | 关闭旧的 `pnpm dev` 终端后重新启动；不要同时开两份服务 |
| 模型判断提示 Token 超限 | 检查 `.env` 中的 `JUDGMENT_CONTEXT_MAX_TOKENS`；不要通过删减必需证据绕过完整性校验 |
| ETF 无法估值 | 当前 ETF 数据链仍在开发中，系统会明确阻塞而不是生成近似结果 |

## 12. 依赖与许可

项目主要组件：

- 前端：Vue 3、TypeScript、Vite、Naive UI、ECharts；
- 后端：FastAPI、SQLAlchemy、Alembic；
- 数据库：SQLite；
- 模型服务：DeepSeek 官方 Chat Completions API；
- 数据来源：公开行情、财务、公告、宏观和历史估值数据。

项目自身以 GNU GPL v3.0（`GPL-3.0-only`）授权。第三方组件、数据服务和 DeepSeek API 仍分别适用各自的许可证与服务条款。
