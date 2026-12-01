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

The worker still uses the existing Codex valuation chain. The independent WP5-WP7 services now cover offline judgment, deterministic assembly, replay, targeted recomputation, and blocked-run diagnosis. Switching the production worker remains a separate integration step and must not happen before replay and diagnostics are wired in.

Production rollout currently has two stages:

- `VALUATION_PIPELINE_MODE=legacy` is the default and runs only the existing production chain.
- `VALUATION_PIPELINE_MODE=shadow` keeps legacy as the official result producer, then builds a new packet, runs its quality gate and change detector, and writes audit artifacts into `storage/shadow_runs/job-{id}/`.

Shadow defaults to packet/change-set audit with `awaiting_judgment`, avoiding implicit Codex token use. With `SHADOW_LLM_ENABLED=true`, it runs the network-disabled judgment layer and then executes selected registry models, saving `llm_judgment.json`, `model_results.json`, and `calculation_trace.json`. Every model input must map to a packet fact or judgment assumption; missing inputs become structured blocks. Point-in-time planners currently cover PB-ROE, P/EV, normalized-earnings PE, Gordon, and PEG.

After analysis models finish, shadow runs fair-range, safety-margin, expected-return, position-allocation, price-ladder, and maximum-drawdown models, then attempts schema 1.2 card assembly. Cards require traceable PE, after-tax dividend yield, PB percentile, macro rates/FX, and stress price inputs. Missing data yields `card_blocked`; success writes `card_assembly_input.json`, `card.json`, and `validation_report.json` with status `card_completed`. Neither path creates a ValuationReport or recalculates rankings.

With `SHADOW_SUPPLEMENTAL_REFRESH_ENABLED=true`, shadow explicitly refreshes A-share valuation history and dividend data before the packet; this is disabled by default to avoid unexpected network calls. The valuation-history normalizer derives `valuation.pb_percentile` from the PB series available at that time. A versioned `after_tax_dividend_yield` model converts reported yield with the judgment tax assumption. Available `rf_cny`, `rf_usd`, `usd_cny`, and `hkd_cny` MacroObservations are injected into the packet with observation references.

When status is `card_completed`, shadow produces a complete `publication_bundle.json` under `storage/shadow_bundles/`, including packet, change sets, judgment, models, trace, card, validation, context, token usage, attempts, and raw source snapshots. The bundle supports the same verify/replay path as production publications but still never writes a formal ValuationRun, ValuationReport, or ranking.

Each shadow attempt is also indexed in the unified `valuation_runs` table with `shadow_completed`, `shadow_card_blocked`, `shadow_awaiting_judgment`, `shadow_blocked`, or `shadow_failed`. These rows have no ValuationReport and are never considered formal valuations by review or ranking. Jobs link through `related_valuation_run_id`; `GET /api/v1/instruments/{id}/valuation-runs` lists run history, and run detail, changes, and replay accept shadow run IDs. The formal published run remains separate.

Developers can run one pilot with `python -m app.cli valuation shadow --instrument-id <id> [--llm] [--supplemental] [--force-judgment]`. A normal run reuses the previous judgment when the change set does not require an LLM; `--force-judgment` is reserved for an explicit manual reassessment and records both `change_set.judgment_override.json` and `judgment_forced=true`. A real China Merchants Bank pilot now reaches an accepted packet, network-disabled judgment, market-scoped A/H models, a complete card, a replayable bundle, and trace verification.

A/H cards now support market-scoped model results through `model_result.market` and `model:id@A` / `model:id@H` references. Each market computes PE/PB, fair ranges, and after-tax dividend yield from its local price, CNY FX rate, EPS, BPS, DPS, tax, and required return. H values are then converted to HKD through the versioned FX model, while the cross-market section uses nominal A/H premium. No market receives copied values from another market.

Required returns use explicit conservative market assumptions: `required_return_a` defaults to 11.5%, `h_share_premium` to 1.0%, and `required_return_h` must equal their sum, defaulting to 12.5%. Judgment validation rejects inconsistent combinations. A legacy judgment containing only `required_return` is retained for audit but explicitly receives the three market-level assumptions. New judgments still provide assumptions and evidence through the LLM; these discount parameters never generate financial facts.

Judgment `model_selection` may only choose analysis models (PB-ROE, P/EV, normalized PE, Gordon, and PEG); market valuation, FX conversion, fair ranges, safety margins, returns, positions, and drawdown models are appended deterministically. Each analysis model declares its own assumptions, such as `fair_pe_low/mid/high` for normalized PE and `growth_pct` for PEG. Reused judgments are re-admitted before use; an invalid judgment is escalated for LLM refresh even when packet facts are unchanged.

Eastmoney `RPT_VALUEANALYSIS_DET` still does not cover H shares, so the H-share PB percentile is now a reproducible derived fact. Tencent supplies up to 60 months of unadjusted H-share monthly closes, Frankfurter supplies the matching historical HKD/CNY series, and Eastmoney financial indicators supply `REPORT_DATE/NOTICE_DATE/BPS`. For each observation date only BPS already visible by its announcement date is used; PB is computed as `H close × HKD/CNY ÷ BPS`, and the percentile is calculated over the visible history. At least 36 months are required, the latest price may be at most seven days old, and all three inputs retain separate attempts and raw snapshots. The fact uses `available_at_basis=inferred` and `backtest_eligible=false`; metadata records sample size, FX date, BPS period and announcement date, all three snapshot/attempt references, and the series hash. It uses the same A-share reported BPS basis as the A/H models and never copies the A-share PB percentile.

Macro collection now reads the China 10Y government spot yield from ChinaBond, US10Y from FRED `DGS10`, and USD/CNY plus USD/HKD from Frankfurter, deriving HKD/CNY. Successful requests, same-source retry failures, and parse failures all create `source_fetch_attempts`; response bodies are retained as snapshots, and HTTP, network, empty-data, and schema-drift failures use stable error codes. Only transient failures receive bounded same-source retries. If a source fails, a complete value may be reused only when it remains within the 10-day policy window and is explicitly listed in `supplemental_refresh.reused_keys`; stale or future values and partial metric groups cannot enter a new packet, and scoring-layer defaults are never substituted. No independent, semantically equivalent backup provider is wired yet, so a cache miss beyond that window still blocks honestly. A real China Merchants Bank supplemental run now produces a complete A/H card and replayable bundle; the H-share PB percentile is 40%, and both bundle replay and trace verification pass.

The financial normalizer now emits TTM measures: EPS and parent net profit use `prior annual − prior-year YTD + current YTD`; ROE divides TTM parent profit by average opening and closing parent equity; and cash dividend per share sums implemented ex-dividend events in the prior 365 days. Market valuation, PB-ROE, normalized PE, and PEG prefer the newest TTM fields instead of treating quarterly YTD or a single dividend event as an annual figure. The packet-summary evidence index prioritizes macro, A/H quotes, core TTM financials, dividends, and valuation percentiles so macro evidence is visible to judgment. The first appearance of a TTM financial measure triggers a judgment refresh.

With the conservative market required returns, the real China Merchants Bank shadow card now has fair midpoints of CNY 46.71 and HKD 54.93, versus CNY 47.80 and HKD 53.50 on the legacy card, narrowing the difference to roughly 2%–3%. Shadow A/H PE is 7.25/7.64 versus 7.24/7.88, with A/H percentiles at 10%/40%. Deterministic metrics, discounting, and the legacy card are now broadly aligned. The new chain can proceed as a candidate for production `new` mode, but additional financial and non-financial instruments still need multi-path pilots before switching.

Current real multi-path results: the financial A/H path produces a complete card and replayable bundle; the CATL cyclical path completes judgment, normalized earnings, and market models but correctly blocks the card because the H-share listing has less than 36 months of history; the Hong Kong securities ETF blocks at packet quality because no traceable representative PB is available; no real stable-growth sample exists yet. Production `new` mode therefore remains disabled until ETF constituent weights/PB history and a stable-growth pilot are added.

Evidence lookup accepts both full packets and summary `key_metrics`. Snapshot text decoding prefers the `Content-Type` charset and decompresses only when gzip magic bytes are present, avoiding double decompression of bodies already decoded by the HTTP client.

Shadow output is stored only in `job_runs.details.shadow_pipeline` with `candidate_created=false` and `ranking_modified=false`. A shadow block or internal failure cannot replace the legacy result or enter review.

`new` mode now creates deterministic single-instrument candidates. The worker runs packet, judgment, models, card assembly, and a publication bundle; only `card_completed` results are imported as `needs_review` with a formal `awaiting_review` run. Data, model, and card blocks remain under `new_runs/` and cannot create reports or alter rankings. Approval reuses the existing review, publication, and ranking chain. ETF remains explicitly blocked with `unsupported_path`; see `docs/etf-valuation-todo.md`.

## Deterministic model engine

`apps/api/app/valuation/registry.py` is the single registry for model IDs, formula versions, required inputs, outputs, and display LaTeX. The executor invokes explicit Python functions only; it accepts neither runtime expressions nor LLM-generated code.

Each model execution produces:

- `model_result`: version, parameters, input hash, numeric outputs, and calculation nodes;
- `calculation_trace`: model versions, input hashes, all nodes, and a trace hash.

The registry currently includes safety margin, expected return, position tranches, a position-price ladder, maximum drawdown, PB-ROE, normalized-earnings PE, EV/EBITDA, ETF harmonic PB, NAV premium/discount, index percentile, Gordon, PEG, P/EV, and A/H premium decomposition. `valuation/card_builder.py` connects model results to schema 1.2 card assembly.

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

## Deterministic cards and publication bundles

`valuation/card_builder.py` accepts only an accepted packet, a validated judgment, and model results from the same run. Price may come from a fact or metric, but fair ranges, safety margin, expected return, drawdown, and position prices must resolve to model outputs. Any missing or unsourced value returns a structured `blocked` result; the builder never fills zero or asks an LLM to invent a number.

A judgment now carries qualitative industry stage, per-market certainty, risk statements, conclusion, and confidence. These fields cannot generate financial facts or valuation numbers. Quality, cycle, risk, and conclusion sections can reuse stable section-key caches and are serialized with the same canonical JSON rules.

`valuation/publication.py` atomically writes `storage/runs/<run>/` with the packet, judgment, model results, trace, card, validation report, source snapshot manifest, immutable raw snapshots, and `publication_bundle.json`. JSON uses UTF-8, sorted keys, compact separators, and one trailing newline. The manifest records byte length and SHA-256 for every bundle artifact; the bundle hash covers the canonical manifest without its own hash. Files are written to staging, self-verified, atomically renamed, then linked in a database transaction. A database failure creates an `.orphan` marker, so no reviewable candidate can lack bundle files.

`valuation_reports.valuation_run_id` links new reports to their run. Approval rechecks the bundle hash, every file hash, schema 1.2, packet/judgment/model/trace lineage, and snapshot completeness. Historical reports without a run ID retain the legacy approval path. Blocked or failed runs never enter review or trigger ranking.

When only prices, rates, FX, or model outputs change and the conclusion does not cross a decision threshold, `carry_forward_judgment` can retain the prior qualitative judgment and rebind the packet hash. Any change requiring LLM review rejects that shortcut.

## Offline replay, diffs, and blocked-run diagnosis

`valuation replay --bundle ...` verifies the publication bundle, then reruns registered Python models from the frozen `input_values`, `input_refs`, and `parameters`. It rebuilds the calculation trace and card. Any byte-level difference in models, trace, or card fails the command.

`valuation verify-trace` checks packet hashes, judgment binding, model versions, input and parameter hashes, cache keys, fact/metric/assumption/macro references, node hashes, and the trace hash. The model cache key is:

```text
sha256(input_hash + model_version + parameters_hash)
```

`valuation changes` compares facts, derived metrics, assumptions, model outputs, and card text across two runs, then reports reused and invalidated sections with reasons. Combined with `llm_usage.json`, it proves whether a price-only update made zero LLM calls.

`valuation explain-blocked` reads only collection results, run manifests, validation reports, attempts, and snapshot chains for blocked or failed runs. It returns the primary error, retryability, evidence, and repair hints with `replayable=false`; it never presents a failed run as a valid valuation.

Other CLI entry points include `prepare`, `judge` with optional `--dry-run`, `calculate`, `assemble`, `budget`, and the replay/verify commands described above.

## Run audit UI and investment backtests

`GET /api/v1/valuation-runs/{run_id}` returns the packet, facts, derived metrics, source snapshots, assumptions, model results, calculation trace, formula cards, and card for one run. Optional `fact_id`, `metric_id`, and `model_id` filters narrow evidence and calculation lineage. `GET /api/v1/valuation-runs/compare` compares two publications.

Valuation details expose an evidence/calculation drawer for cards linked to a valuation run, and the job table exposes the same drawer for linked runs. It shows run status, prior-version availability, blocking errors, attempt/snapshot chains, and artifact hashes. Blocked or failed runs are explicitly marked non-replayable and never present an old card as the current result.

Formula cards read `formula_id`, version, LaTeX, output substitution, and nodes from the active model registry, so a fair-value range can be traced back to facts and assumptions.

`app/services/backtest.py` separates investment backtests from audit replay. A backtest requires explicit historical universe snapshots. Each rebalance date builds point-in-time packets only for instruments in that universe, with facts constrained by `available_at <= signal_date` and quotes by `observed_at <= signal_date`. Future prices are used only to calculate fixed-horizon outcomes and never enter selection or valuation inputs.

The backtest configuration fixes rebalance intervals, holding days, round-trip transaction costs, benchmark listing, and maximum positions. Output includes selected and blocked instruments, portfolio, benchmark and excess returns, and a zero-LLM-call record. Current instrument enabled flags are never used to reconstruct the historical universe.

## Ask Codex and per-instrument conversations

`.codex/skills/valuation-explain` is an independent read-only explanation skill. Each request copies only that skill into a temporary `.codex/skills/valuation-explain` directory and starts Codex there with `sandbox_workspace_write.network_access=false`, preventing the networked valuation skill or other project skills from loading.

The explanation context contains only the selected instrument, published run, packet summary, selected evidence, related model results/nodes, trace, assumptions, risk judgments, and recent conversation. Other instruments, arbitrary historical cards, mutable databases, and job APIs are excluded. Requested refs must belong to the current run; output must pass `explanation_v1`. Out-of-run refs, run mismatches, and what-if requests without a deterministic simulation are blocked.

Conversations are isolated by `instrument_id`, and every message retains the valuation run selected when it was sent. A newer publication updates only the conversation version notice; old messages, refs, and answers remain byte-stable. Messages store content blocks, grounding status, skill/version, context/prompt/explanation hashes, model version, and token usage. Deletion is soft and never affects valuation, review, ranking, or publication bundles.

The web UI adds a “问 Codex” drawer from valuation details and per-fact/formula/assumption/risk entry points inside the evidence drawer. Users can continue history, see outdated-version notices, and inspect citations. Explanation failures do not block valuation publication.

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
