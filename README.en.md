<p align="center">
  <a href="./README.md">简体中文</a>
  &nbsp;|&nbsp;
  <a href="./README.en.md"><strong>English</strong></a>
</p>

# Valuation Radar

Valuation Radar is a local-first AI valuation workspace for value-investing research. It gives DeepSeek the tasks of reading evidence, checking data, and forming judgments, while deterministic software calculates value, position plans, expected returns, and publication checks. A web interface presents rankings, valuation details, evidence chains, and calculation traces.

You do not need to reorganize every financial statement by hand, and the system does not ask an AI model to guess a target price. The core principle is:

> **AI forms evidence-based judgments; deterministic programs perform auditable calculations. Every result that enters a ranking answers where the numbers came from, why they were calculated that way, and what changed since the previous run.**

> **Project status: early development.** Features, data coverage, valuation contracts, and the interface are still evolving quickly. The project has not reached a stable release, and contributors are welcome to help improve it.

## Live demo

No installation is required. Open the [Valuation Radar static demo](https://radiation-2077.github.io/Valuation-Radar/) to explore ranking filters, valuation details, assumption simulation, Ask AI, jobs, and the instrument library. The demo uses frozen sample data and does not connect to live market data or DeepSeek.

## Investment philosophy and intended audience

Valuation Radar advocates **buying good companies at reasonable prices and holding them for the long term**. It helps users understand business quality, earnings power, and valuation levels to identify long-term opportunities with a margin of safety, rather than predicting short-term price moves or chasing market themes.

It is intended for:

- individual investors who follow long-term value investing and want a systematic way to study company quality, fair value, and buy prices;
- independent researchers who want AI to reduce data organization and preliminary analysis work while keeping sources, assumptions, formulas, and calculations visible;
- users willing to run a local tool, configure a DeepSeek API token, and follow a research process that validates evidence before reaching a conclusion;
- small research teams that track a limited set of companies, compare valuations across markets, and preserve the basis of historical decisions.

It is not intended for:

- short-term trading, frequent market timing, theme speculation, or expectations of fast, guaranteed returns;
- users who only want a black-box target price, buy/sell signal, or investment instruction without examining evidence and risk;
- production systems requiring multi-user accounts, permission isolation, and public-internet deployment.

## Four core advantages

| Advantage | What you get | How the system provides it |
|---|---|---|
| **AI valuation** | Enter a company name or code to start evidence refresh and valuation, with business analysis, route selection, assumption calibration, and conclusions generated automatically | DeepSeek produces structured judgments only; fair value, margin of safety, expected return, and position plans are calculated by versioned Python models |
| **Traceable chain** | Every published report shows data sources, financial facts, assumptions, model formulas, calculation nodes, and historical versions | Raw responses, facts, frozen valuation packets, AI judgments, model traces, cards, and publication bundles retain versions and hashes |
| **Low token usage** | Daily price changes do not repeatedly consume model budget, and Ask AI does not send the entire report every time | Valuation judgment runs again only on the first analysis or material changes to financials, business evidence, or classification; price-only changes recalculate deterministic models directly; Ask AI retrieves only question-relevant context |
| **Consistent results across runs** | The same evidence, model version, and assumptions produce the same calculation results; historical conclusions remain replayable and comparable | Judgments pass local schema, evidence-reference, and parameter-bound validation; frozen inputs can be reused; formulas and outputs are reproducible; publication uses an atomic transaction |

## Screenshots

### Risk-adjusted rankings

![Risk-adjusted rankings dashboard](docs/screenshots/dashboard.png)

### Light theme

![Light-theme rankings dashboard](docs/screenshots/dashboard-light.png)

### Valuation details, evidence chain, and Ask AI

![Valuation details and Ask AI](docs/screenshots/valuation-detail.png)

### Instrument library search

![Instrument library search and filtering](docs/screenshots/instrument-library.png)

### Updates and task status

![Data updates and task status](docs/screenshots/updates.png)

### Task details and execution stages

![Task execution stages and DeepSeek usage](docs/screenshots/task-detail.png)

## What you can do

- Add A-share and H-share companies by name or security code, with automatic A/H listing resolution.
- Refresh quotes, financials, business evidence, macro data, dividends, analyst forecasts, and valuation history.
- Review fair-value ranges, margin of safety, quality scores, expected returns, position plans, and risks.
- Compare conservative, balanced, and aggressive risk-preference rankings.
- Inspect evidence sources, assumptions, model formulas, and step-by-step calculations on any published report.
- Ask AI about the current valuation, cross-instrument comparisons, assumption changes, or data quality, with optional deep thinking, web search, and conversation history.
- Configure automatic updates on trading days so valuations and rankings stay current.

## Quick start

The first deployment requires Python 3.12+, Node.js 22+, pnpm 11.10.0, and a DeepSeek API token. Full installation commands for macOS, Ubuntu, and WSL2, backup and upgrade steps, and troubleshooting are in the [Deployment Guide](docs/en/deployment.md).

Minimal flow:

```bash
git clone <repository-url>
cd valuation-web
pnpm run bootstrap
pnpm dev
```

Open <http://127.0.0.1:5173>, save your token in **Update Center → DeepSeek API direct connection**, and click **Add instrument**. For example, entering `贵州茅台` resolves to `600519.SH` and starts evidence refresh and valuation.

> Valuation judgment and Ask AI use only the official DeepSeek API and do not depend on an external model CLI. If no token is configured, the system reports a clear error instead of silently switching providers.

## Documentation

| Document | Intended for | Contents |
|---|---|---|
| [Live Static Demo](https://radiation-2077.github.io/Valuation-Radar/) | Readers who want to explore the interface before deploying | Frontend-only GitHub Pages demo with no backend or external API; build instructions are in [static_demo](static_demo/README.md) |
| [Deployment Guide](docs/en/deployment.md) | First-time users and operators | Environment setup, one-command installation, DeepSeek configuration, first valuation, backups, upgrades, and troubleshooting |
| [System Architecture](docs/en/architecture.md) | Readers who want to understand how the product works | Boundary between AI and deterministic software, end-to-end chain, traceability, token efficiency, and consistency |
| [Decision Tree: From Calibration to Valuation Framework](docs/en/valuation-decision-tree.md) | Readers who want to know why a model is selected | Asset classification, quality profiles, model selection, default assumptions, and blocking rules |
| [Development TODO](docs/todo/README.md) | Project maintainers | ETF, quality scoring, and UI localization work still in progress (Chinese only) |

## Data and security

- The database, raw responses, task artifacts, and DeepSeek token are stored locally under `storage/` and excluded from Git.
- The DeepSeek token is stored in `storage/private/`; the API and web UI expose only a masked suffix.
- The application has no built-in authentication or access control. Use it locally or only on a trusted private network, and do not expose it directly to the public internet.
- If required data is missing, stale, conflicting, or fails integrity checks, the valuation is marked `blocked` and the previously published report and ranking remain unchanged.
- New quotes affect only the current margin of safety and rankings; they never overwrite the frozen fair-value basis of a historical report.

## Scope and disclaimer

The current release focuses on A-share and H-share companies and is primarily tested on Linux. macOS is supported; on Windows, use WSL2. The complete ETF chain for constituents, index history, and NAV premium/discount is still under development, so ETF valuations are explicitly blocked instead of producing unauditable results.

All analysis is for research and learning only. It is not investment advice and does not guarantee returns.

## Join development

Valuation Radar is still in early development. There is substantial work to do across asset coverage, data collection, valuation frameworks, AI judgment, frontend interaction, testing, and documentation.

Contributors interested in value investing, AI valuation, financial data engineering, frontend or backend development, and technical documentation are welcome:

- start with the [Deployment Guide](docs/en/deployment.md) and [System Architecture](docs/en/architecture.md) to run the project locally;
- use [GitHub Issues](https://github.com/Radiation-2077/Valuation-Radar/issues) to report problems, suggest improvements, or discuss requirements;
- submit focused Pull Requests with the necessary tests and documentation;
- help improve data sources, model validation, the ETF data chain, and the user experience.

## Acknowledgements

Valuation Radar would not be possible without the support of the following people and projects:

- Thanks to Uncle Liang for the [DeepSeek](https://www.deepseek.com/) support.
- Thanks to [Vue](https://vuejs.org/) and [Naive UI](https://www.naiveui.com/) for providing reliable and approachable frontend foundations.

## License

Copyright (C) 2026 Valuation Radar contributors.

This project is licensed solely under the GNU General Public License v3.0 (SPDX: `GPL-3.0-only`) and does not automatically apply any later version. Third-party components, market-data providers, and the DeepSeek API remain subject to their own terms and licenses.
