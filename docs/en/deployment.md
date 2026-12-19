<p align="center">
  <a href="../deployment.md">简体中文</a>
  &nbsp;|&nbsp;
  <a href="./deployment.md"><strong>English</strong></a>
</p>

# Deployment Guide

This guide is for users installing and using Valuation Radar for the first time. Follow the steps in order and copy the commands; no prior understanding of the source code is required.

> This version is intended for local or trusted private-network use. It is not a public-internet production deployment guide. The application has no built-in authentication or access control, so do not expose it directly to the public internet.

## 1. Checklist

| Item | Requirement | Purpose |
|---|---|---|
| Operating system | Linux or macOS; Windows users should use WSL2 | Run the services |
| Python | 3.12 or newer | API, data collection, and valuation models |
| Node.js | 22 or newer, preferably 22 LTS | Web interface and project commands |
| pnpm | 11.10.0 | Install and start the workspace consistently |
| Git | A recent version | Download and update the code |
| DeepSeek API token | Account balance and model access required | Valuation judgment and Ask AI |
| Disk space | At least 2 GB recommended | Database, snapshots, and valuation artifacts |
| Network | Access to DeepSeek, market quotes, and public financial sources | Data refresh and model calls |

No separate database installation is needed. The project uses the SQLite library bundled with Python.

## 2. Install prerequisites

If your Linux/macOS environment already has these tools, skip to step 3.

### Ubuntu or WSL2

Windows users should first install WSL2 from PowerShell:

```powershell
wsl --install -d Ubuntu-24.04
```

After installation, open the Ubuntu terminal from the Start menu. Run the following commands in Ubuntu, not in Windows PowerShell.

```bash
sudo apt update
sudo apt install -y git python3.12 python3.12-venv curl

curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt install -y nodejs

corepack enable
corepack prepare pnpm@11.10.0 --activate
```

If `corepack enable` does not have permission, use:

```bash
sudo npm install --global pnpm@11.10.0
```

Check the versions:

```bash
python3 --version
node --version
pnpm --version
```

You should see Python 3.12+, Node.js 22+, and pnpm 11.10.0.

### macOS

Install prerequisites with Homebrew:

```bash
brew install git python@3.12 node

corepack enable
corepack prepare pnpm@11.10.0 --activate
```

Check the versions:

```bash
python3.12 --version
node --version
pnpm --version
```

## 3. Download and initialize the project

Replace the repository address below with your actual repository URL:

```bash
git clone <repository-url>
cd valuation-web
```

Run the one-time initialization:

```bash
pnpm run bootstrap
```

This command automatically:

1. creates `.env` from the example file if it does not exist;
2. creates an isolated Python environment in `.venv`;
3. installs backend and frontend dependencies;
4. creates the `storage/` runtime directory;
5. initializes or upgrades the SQLite database.

Initialization is complete when `Bootstrap complete` appears. It is safe to run again.

## 4. Start the services

From the project directory:

```bash
pnpm dev
```

This starts all required components:

| Service | Address or responsibility |
|---|---|
| Web interface | <http://127.0.0.1:5173> |
| API | <http://127.0.0.1:8000> |
| API documentation | <http://127.0.0.1:8000/docs> |
| worker | Executes background work such as evidence refresh and valuation |
| scheduler | Creates update jobs for trading days and configured times |

Open <http://127.0.0.1:5173> in a browser. Press `Ctrl+C` to stop all services.

> Do not start only `pnpm dev:web`. Without the worker, evidence refresh and valuation jobs remain queued indefinitely.

## 5. Configure DeepSeek

Open the web app, go to **Update Center**, and find **DeepSeek API direct connection**:

1. Paste the DeepSeek API token.
2. Select the chat model used by Ask AI.
3. Select the model used for valuation judgment.
4. Save.

The default supported models are `deepseek-flash` and `deepseek-v4-pro`. Valuation judgment and Ask AI share one token, but the two models can be selected independently.

Configuration behavior:

- The token is stored locally in `storage/private/deepseek.json` and is excluded from Git.
- The page and API expose only a masked suffix.
- Changes in the Update Center take effect immediately; no restart is required.
- Without a token, valuations that require fresh judgment fail with a clear message instead of falling back to another CLI.
- Deep thinking and web search run on DeepSeek's servers and depend on account access and service terms.

You can also configure the project in `.env` before startup:

```dotenv
DEEPSEEK_MODEL=deepseek-flash
DEEPSEEK_JUDGMENT_MODEL=deepseek-flash
DEEPSEEK_API_KEY=
```

Update Center settings take precedence over `.env`. Restart `pnpm dev` after editing `.env`.

## 6. Complete the first valuation

1. On the home page, click **Add instrument and request AI valuation**.
2. Enter a company name such as `贵州茅台`. The security code is optional; you may also enter `600519.SH` or `600519.SH,03968.HK`.
3. Click **Add and start valuation**.
4. The system creates evidence-refresh and valuation jobs. Progress appears in **Update Center**.
5. After the jobs succeed, valuation details and rankings update automatically.

The first run must collect evidence and wait for DeepSeek judgment, usually taking one to several minutes. Progress and phases are visible in the Update Center.

### Understanding task states

| State | Meaning | Action |
|---|---|---|
| `succeeded` | The run completed successfully | Open the report and rankings |
| `partial` | Some sources did not update | Inspect details for failed sources; full valuation validation separately decides whether valuation can continue |
| `blocked` | Required data is missing, stale, or conflicting, or judgment failed validation | Nothing is published and the previous report remains valid; inspect the cause and retry |
| `failed` | A software, network, or runtime error occurred | Inspect details, confirm services and connectivity, then retry |
| `interrupted` | A service restart or similar event interrupted execution | Click **Restart** in task details |

## 7. Inspect valuation and evidence

Valuation details show:

- current price, fair-value range, and margin of safety;
- quality score, risks, expected return, and position plan;
- A/H cross-market comparison;
- **Evidence and calculation process**: data sources, financial facts, assumptions, formulas, and calculation nodes;
- **Ask AI**: continue asking questions about the published report.

New quotes update only the current margin of safety and rankings. They do not change the frozen fair-value basis recorded in historical reports.

## 8. Automatic updates

In **Update Center**, configure:

- whether automatic updates are enabled;
- frequency, execution time, and trading calendar;
- update scope;
- revaluation policy.

Automatic jobs require both the worker and scheduler. `pnpm dev` starts both.

## 9. Stop, back up, and upgrade

### Stop services

Press `Ctrl+C` in the terminal running `pnpm dev`. The database and published results remain in `storage/` and are reused the next time `pnpm dev` starts.

### Backup

The safest option is to stop the services and copy the entire `storage/` directory to a secure location. It contains:

- `storage/app.db`: instruments, reports, rankings, jobs, and facts;
- `storage/source_snapshots/`: raw source responses;
- `storage/runs/` and `storage/valuation_work/`: valuation artifacts;
- `storage/private/`: DeepSeek tokens and other private data; store backups securely.

If the `sqlite3` command-line tool is installed, you can also back up the database while services are running:

```bash
mkdir -p storage/backups
sqlite3 storage/app.db ".backup storage/backups/app-$(date +%Y%m%d-%H%M%S).db"
```

### Upgrade

After updating the code, rerun initialization and start the services:

```bash
git pull
pnpm run bootstrap
pnpm dev
```

`bootstrap` reinstalls locked dependencies and applies database migrations. Existing `.env` and `storage/` data are preserved.

## 10. Network access and security

- The web server is reachable from the same local network by default. The API listens only on `127.0.0.1` and is proxied by the web server on the same machine.
- Use the application locally or on a trusted private network only. Do not configure public port forwarding.
- Never publish `.env`, `storage/private/`, databases, or runtime snapshots to a public repository.
- The token field in Update Center does not expose the full secret. If you suspect a leak, revoke the token in the DeepSeek console and save a new one immediately.
- Confirm the licensing, rate limits, and terms of any third-party market or financial data source before use.

## 11. Troubleshooting

| Symptom | Resolution |
|---|---|
| `pnpm: command not found` | Run `corepack enable && corepack prepare pnpm@11.10.0 --activate`, or install with `npm install -g pnpm@11.10.0` |
| `bootstrap` cannot find Python 3.12 | Install Python 3.12, or run `PYTHON=/absolute/path/python3.12 pnpm run bootstrap` |
| Web page will not open | Confirm the `pnpm dev` terminal is still running and open <http://127.0.0.1:5173> |
| Page says the API is unavailable | Open <http://127.0.0.1:8000/health>; a normal response is `{"status":"ok",...}` |
| Jobs stay queued | Check that `pnpm dev` started the worker; running only the web server is insufficient |
| DeepSeek returns 401/403 | Save the token again in Update Center and confirm account balance, model access, and service status |
| Valuation shows `blocked` | Open task details for missing data, source conflicts, or validation errors; after resolving, click **Restart** |
| A new installation has no rankings | This is normal. Add an instrument on the home page and wait for its first valuation |
| Ports 5173 or 8000 are already in use | Close the old `pnpm dev` terminal and restart; do not run two copies at once |
| Judgment reports a token-limit error | Check `JUDGMENT_CONTEXT_MAX_TOKENS` in `.env`; do not bypass integrity checks by deleting required evidence |
| ETF valuation is unavailable | The ETF data chain is still under development. The system blocks it instead of producing an approximation |

## 12. Dependencies and licensing

Main components:

- Frontend: Vue 3, TypeScript, Vite, Naive UI, ECharts;
- Backend: FastAPI, SQLAlchemy, Alembic;
- Database: SQLite;
- Model service: official DeepSeek Chat Completions API;
- Data sources: public quotes, financials, announcements, macro data, and historical valuation data.

The project itself is licensed under GNU GPL v3.0 (`GPL-3.0-only`). Third-party components, data services, and the DeepSeek API remain subject to their respective licenses and terms.
