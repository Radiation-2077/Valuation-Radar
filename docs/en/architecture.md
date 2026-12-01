<p align="center">
  <a href="../architecture.md">简体中文</a>
  &nbsp;|&nbsp;
  <a href="./architecture.md"><strong>English</strong></a>
</p>

# System Architecture

> **Scope:** The project is currently developed and validated primarily for the A-share market and Linux. The AI valuation logic itself is not market-specific. Non-A-share markets and non-Linux environments have not been tested; verify them yourself and use them at your own risk. The project follows a long-term value-investing approach: buy good companies at reasonable or cheap prices and hold them for the long term; it is not intended for short-term speculation.

## Runtime units

| Process | Responsibility |
|---|---|
| `web` | Vue 3 + Naive UI SPA for rankings, in-page details, schedules, and review status |
| `api` | FastAPI service for queries and job submission |
| `scheduler` | Checks schedules against the trading calendar and creates idempotent jobs |
| `worker` | Runs market refreshes or Codex valuation jobs |

In development, `pnpm dev` at the repository root starts all four processes. The API defaults to `127.0.0.1:8000`, and the frontend defaults to `127.0.0.1:5173`.

## Data boundaries

```text
read-only inputs
  LEGACY_DATA_DIR/*.json (default: ../data)
  LEGACY_COMMON_DIR or storage/common/*.json

runtime source of truth
  storage/app.db

immutable artifacts
  storage/source_snapshots/ (content-addressed raw responses)
  storage/staging/
  valuation packet / packet summary / collection result (written by prepare-valuation)
```

The database is the source of truth for web queries. Valuation cards are an import, export, and audit format. Complete frontend details render dynamically from the database; no per-instrument HTML is stored.

## Key tables

| Table | Description |
|---|---|
| `instruments` / `listings` | Instruments and "instrument × market" listing units |
| `valuation_reports` | Immutable valuation report versions and publication status |
| `valuation_markets` | Per-market fair-value ranges, returns, drawdowns, and position sizing |
| `quote_observations` | Market quote snapshots |
| `macro_observations` | Facts such as interest rates, exchange rates, and A/H premiums |
| `source_fetch_attempts` | Every request, retry, fallback, and failure |
| `source_snapshots` | Raw response content, hashes, timing, and validation status |
| `adapter_health` | Consecutive failures and cooldown state per provider adapter |
| `fact_observations` | Immutable normalized facts with period, basis, unit, and lineage |
| `analysis_section_cache` | Section reuse gated by input hashes and model versions |
| `valuation_packet` files | Frozen model input and source references after quality gating |
| `ranking_runs` / `ranking_entries` | Ranking runs and four-dimensional score snapshots |
| `schedule_settings` | Automatic update schedules |
| `job_runs` | Job states, idempotency keys, and structured results |
| `ai_runs` | Codex CLI versions, logs, and candidate-artifact records |

## Ranking updates

1. Select the latest published valuation version for each instrument.
2. Calculate the current margin of safety using the latest quotes.
3. Replace the previous risk-free rate with the latest macro data.
4. Calculate all three rankings using the existing `investment-ranking` methodology.
5. Persist a `ranking_run` without modifying historical valuation reports.

When a market refresh is partial, retrieved quotes may still be stored, but a new ranking is not published by default from a mix of fresh and stale inputs. If required quotes or macro data are not fresh, the previous complete ranking remains active with an update-blocked indicator.

## Codex valuation

1. The API creates a `valuation_refresh` job.
2. The worker creates `storage/staging/job-{id}/`.
3. The worker refreshes quotes and records every fetch attempt and raw snapshot. If Tencent is unavailable, only missing listings may use the approved Sina price fallback.
4. It copies fresh macro entries from `common/`, writes the previous valuation card, latest quote evidence, and the prompt. Expired cache entries are diagnostic only.
5. Financial, dividend, and valuation-history adapters normalize raw responses into facts. Revenue and parent net profit are crosschecked through both the indicator and income-statement endpoints.
6. `codex exec` runs in the isolated directory and is instructed to invoke the `value-investing` Skill. The Codex runtime must be able to see the project-level or global Skill; see [Codex Skill setup](CODEX_SKILLS.md).
7. Python validates the exit code, valuation-card schema, dates, and instrument name.
8. The candidate report is stored with `needs_review` status.
9. Only a manual approval changes it to `published` and triggers ranking recalculation.

## Valuation packet preparation

`python -m app.cli prepare-valuation` builds the following files from quotes, facts, and source snapshots already stored in the database:

```text
collection_result.json
valuation_packet.json
valuation_packet_summary.json
```

The quality gate checks required facts, units, periods, freshness, source conflicts, crosschecks, and raw-snapshot integrity. If any required item fails, only a blocked collection result is written; no packet or summary is generated.

The worker still uses the existing Codex valuation chain. `prepare-valuation` is the independent WP3 preparation entry point; WP5/WP6 will switch the main flow to offline LLM judgment and deterministic assembly.

## Deterministic model engine

`apps/api/app/valuation/registry.py` is the single registry for model IDs, formula versions, required inputs, outputs, and display LaTeX. The executor invokes explicit Python functions only; it accepts neither runtime expressions nor LLM-generated code.

Each model execution produces:

- `model_result`: version, parameters, input hash, numeric outputs, and calculation nodes;
- `calculation_trace`: model versions, input hashes, all nodes, and a trace hash.

The registry currently includes safety margin, expected return, position tranches, PB-ROE, normalized-earnings PE, EV/EBITDA, ETF harmonic PB, NAV premium/discount, index percentile, Gordon, PEG, P/EV, and A/H premium decomposition. Model results are not yet connected to card assembly.

## Incremental LLM context

`change_detector` runs in two phases:

- pre-model: price, financial-period, restatement, formula-version, and classification changes determine whether a judgment LLM call is required;
- post-model: actual model outputs, conclusion thresholds, and risk logic determine whether narrative sections must be refreshed.

When an LLM is required, the context directory contains only the packet summary, pre-model change set, filtered prior judgment, affected evidence, allowed models/tools, and prompt. The full packet, unchanged sections, and all source snapshots are excluded.

A section cache entry is reusable only when its input hashes and model versions match. A judgment patch must match the base judgment and packet hashes and may modify only allowed judgment fields.

The judgment layer uses a dedicated `CodexJudgmentExecutor` with `sandbox_workspace_write.network_access=false`. Codex returns only an `llm_task_result_v1` envelope; the service validates a completed payload as a full judgment or an incremental patch. Paths, models, assumption ranges, and evidence references are all checked before files are accepted.

The judgment service writes context files into a dedicated directory and reads `llm_task_result.json` after Codex exits:

- `completed`: first analysis writes `llm_judgment.json`; incremental analysis validates base hashes, then writes `llm_judgment_patch.json` and the updated judgment;
- `blocked`: writes only `llm_task_blocked.json`, never a judgment;
- invalid paths, models, assumption ranges, evidence refs, or schemas never produce an accepted judgment.

Usage, prompt hash, packet hash, context manifest, and affected sections can be stored on `ai_runs`. The worker has not yet been switched to this judgment service.

Read-only evidence queries:

```bash
node scripts/python.mjs -m app.cli evidence fact --id fact:123
node scripts/python.mjs -m app.cli evidence metric \
  --packet storage/runs/run-x/valuation_packet.json --id metric:pb
node scripts/python.mjs -m app.cli evidence snippet \
  --snapshot-id snap:456 --locator 'result.data[0].PARENTNETPROFIT'
```

## Failure policy

- A partial batch refresh marks the job `partial`; retrieved quotes can still be stored. A single-instrument valuation missing any required market is marked `blocked`.
- If no valid quotes are retrieved for the whole run, the job fails and the previous rankings remain readable.
- A prior historical quote is never reused when the current refresh fails; the valuation job is marked `blocked`.
- Fallback adapters are called only for missing listings. A fallback price does not invent unavailable PE/PB fields.
- Responses over the configured size limit fail with `response_too_large` and are not parsed into facts.
- Expired macro cache entries are not imported as current values.
- Conflicting financial facts are marked `conflicted`; the pipeline never averages, chooses the latest, or silently prefers the primary source.
- Interim and quarterly cumulative values remain `ytd`; TTM and single-quarter values use explicit derivation helpers.
- A Codex timeout, abnormal exit, or invalid artifact rejects the candidate and keeps it out of rankings.
- Database idempotency keys prevent duplicate jobs from synchronized or repeated scheduler triggers.
