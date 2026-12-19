<p align="center">
  <a href="../architecture.md">简体中文</a>
  &nbsp;|&nbsp;
  <a href="./architecture.md"><strong>English</strong></a>
</p>

# System Architecture

> In one sentence: **AI makes evidence-based judgments, deterministic software performs calculations, every step leaves a verifiable record, and only results that pass all checks are published.**

This document explains how the product works for users who do not need a software background. Detailed classification, model selection, and parameter rules are in the [Decision Tree: From Calibration to Valuation Framework](valuation-decision-tree.md).

## 1. Four runtime components

Starting the application launches four processes:

| Component | Responsibility | What users see |
|---|---|---|
| **Web** | Displays rankings, valuation details, tasks, reports, and Ask AI | Browser interaction and results |
| **API** | Serves page actions, stores settings, queries reports, and relays Ask AI | Buttons, page loading, and AI conversations |
| **worker** | Executes quote refreshes, evidence collection, AI judgment, model calculations, and publication | Task progress, results, errors, and timing |
| **scheduler** | Creates scheduled update jobs from trading calendars and configured times | Automatic updates in the Update Center |

The API listens on `http://127.0.0.1:8000` by default; the web app listens on `http://127.0.0.1:5173`.

## 2. How one valuation is completed

```text
public data sources
  ↓ record every request, retry, and raw response
raw response snapshots
  ↓ parse, normalize units, and align reporting periods
financial facts and business evidence
  ↓ validate completeness, freshness, conflicts, and sources
frozen valuation packet
  ↓ decide whether AI must run again
structured AI judgment
  ↓ local schema, reference, and parameter-bound validation
deterministic valuation models
  ↓ formula versions, input hashes, and node-level traces
valuation card and publication bundle
  ↓ per-file hashes, source integrity, and consistency checks
published report, history, and rankings
```

The concrete flow is:

1. **Collect evidence**: retrieve quotes, financials, business information, dividends, analyst forecasts, macro data, Hong Kong valuation history, and bank disclosures.
2. **Freeze inputs**: build an immutable packet for this run and compute its overall hash.
3. **Decide whether AI is needed**: call DeepSeek for an initial valuation, a new financial period, a restatement, a material business change, or a classification change. When only prices change or the inputs are unchanged, reuse the validated judgment or recalculate models directly.
4. **Validate before calculation**: the AI-selected route, models, assumptions, and evidence references must pass local checks. Otherwise the run is blocked and no invalid result enters calculation.
5. **Run deterministic models**: fair value, margin of safety, expected return, position plans, and downside scenarios are calculated by versioned Python models.
6. **Assemble and verify the card**: results must agree with the packet, judgment, model outputs, formula versions, and source snapshots.
7. **Publish atomically**: the report, valuation version, instrument metadata, and rankings update in one transaction. Any failure prevents the run from entering rankings.

## 3. Boundary between AI and software

AI valuation here does not mean asking a model to announce a price. Responsibilities are separated:

| Step | Owner | Description |
|---|---|---|
| Business understanding, moat, industry stage, quality, and risk judgment | **AI** | Must cite collected evidence and return a fixed structure |
| Valuation route, candidate models, and core assumptions | **AI + local rules** | AI may choose only from permitted routes and models; parameters must stay within bounds |
| Fair value, margin of safety, expected return, position plan, and drawdown | **Deterministic models** | The same inputs and model version produce the same result |
| Data integrity, formats, references, parameters, and publication checks | **Local software** | Does not rely on a model declaring that it made no mistake |

This combines AI understanding with the traceability, auditability, and repeatability of deterministic software.

## 4. Traceable chain

Every published result can be reconstructed layer by layer:

```text
raw sources and retry records
  → raw response snapshots (SHA-256)
  → normalized facts (period, unit, source, conflict status)
  → frozen valuation packet (packet hash)
  → AI judgment (request, response, model, token usage)
  → model calculations (formula version, inputs, outputs, node traces)
  → valuation card and publication bundle (card hash / bundle hash)
  → published reports and historical versions
```

Task and report details let users inspect:

- the source, reporting period, and raw snapshot behind each financial fact;
- which assumptions were proposed by AI and which evidence they cite;
- which valuation models were selected and why they apply to the asset;
- formula versions, input values, and every calculation step;
- whether the run called AI again or reused previous judgments or model results;
- how facts, assumptions, models, and conclusions changed between two runs.

## 5. Low token usage

The system does not repeatedly send all source material to a model on every refresh:

1. **Change-triggered judgment**: DeepSeek runs for the initial analysis and material changes. Price-only updates, unchanged inputs, and formula-only recalculations do not rerun valuation judgment.
2. **Reuse of validated judgments**: when a previous judgment remains valid, it is carried forward and only affected financial evidence is replaced.
3. **Bounded context**: valuation judgment receives only the evidence and summaries needed for the current task within an input-token budget. Raw web pages and full conversation history are not injected.
4. **No tools during valuation judgment**: tools and web search are disabled for judgment. All necessary evidence is collected and frozen beforehand, reducing unpredictable calls and extra tokens.
5. **Question-based Ask AI retrieval**: Ask AI retrieves only financial facts, assumptions, formulas, model results, and quality dimensions relevant to the question. Another instrument's summary is added only when the question mentions it.
6. **Visible usage**: each model call records input, cached input, output, and reasoning tokens. Task views show usage, duration, and estimated cost.

Token efficiency comes from eliminating unnecessary calls and unnecessary context, not from removing required evidence or skipping validation.

## 6. Consistent results across runs

Consistency does not depend on forcing a language model to say the same thing every time. It comes from layered constraints:

- **Frozen inputs**: subsequent quotes do not overwrite the packet and snapshots behind a published result.
- **Reuse of valid judgments**: when evidence has not changed materially, a validated judgment is retained so random model variation does not change the historical basis.
- **Deterministic calculation**: model formulas, versions, parameter bounds, and display equations are registered centrally. AI-generated code and model-written final prices are not accepted.
- **Strict validation**: AI output must pass JSON Schema, evidence-reference, route/model admission, assumption-range, and required-return consistency checks.
- **Market-scoped calculation**: A shares and H shares separately use local prices, currencies, EPS, BPS, dividends, and tax rates. Values are never copied from one market to the other.
- **Atomic publication**: failure at any critical step leaves published reports and rankings unchanged.
- **Replayable versions**: the same packet, judgment, model version, and parameters can be recalculated and checked. Historical versions remain available.

## 7. Publication and failure rules

The system does not silently fill gaps merely to produce a result:

| Situation | System behavior |
|---|---|
| Required data is complete and consistent | Proceed to AI judgment and model calculation |
| Two valid sources conflict | Mark `conflicted` and block publication |
| Quotes, financials, or macro data are stale | Mark `blocked`; do not reuse stale data to create a new report |
| AI output has invalid structure, unresolved references, or out-of-range parameters | Local validation fails; no model calculations run |
| Card, model outputs, or sources disagree | Publication verification fails; rankings do not update |
| A previous published report exists | It remains readable; a failed run does not overwrite it |

Common task states:

- `succeeded`: the run completed successfully.
- `partial`: some optional sources did not update. Details list each source; the full valuation validation still decides whether valuation can proceed.
- `blocked`: required evidence is missing, stale, or conflicting, or judgment validation failed. Nothing is published.
- `failed`: a software, network, or runtime error occurred.
- `interrupted`: a service restart or similar event interrupted the run; it can be restarted.

## 8. Ask AI

Ask AI is an auxiliary capability outside the valuation publication chain:

- It uses the official DeepSeek API and shares the token with valuation judgment while allowing separate model selection.
- It reads published reports and read-only evidence; it cannot modify valuations, assumptions, or rankings.
- It retrieves context per question instead of sending the whole report every time.
- It can look up another instrument's latest published summary when relevant.
- Deep thinking and web search are optional, and web sources remain attached to answers.
- Conversations are stored per instrument and shared by A/H pages.
- Responses stream as Markdown, with token usage, first-token latency, and output speed recorded.

## 9. Where data is stored

Runtime data is stored locally under `storage/`; no separate database service is required:

| Path | Contents |
|---|---|
| `storage/app.db` | Instruments, reports, rankings, jobs, facts, and audit records |
| `storage/source_snapshots/` | Raw responses addressed by content hash |
| `storage/valuation_work/` | Packets, judgments, model results, and publication checks |
| `storage/runs/` | Verified publication bundles |
| `storage/explain_runs/` | Ask AI context, output, and performance records |
| `storage/private/` | Private configuration such as the DeepSeek token, excluded from Git |

## 10. Current boundaries

- The current release focuses on A-share and H-share company valuation and is validated primarily on Linux. macOS is supported; Windows users should use WSL2.
- Banks, brokers, insurers, cyclicals, and stable companies already have dedicated quality profiles and valuation models.
- ETF constituent, index-history, and NAV premium/discount chains are not yet complete, so ETF valuations are explicitly blocked rather than published as unauditable approximations.
- The application has no built-in account system and should not be exposed directly to the public internet.
- All results are for research only and are not investment advice.
