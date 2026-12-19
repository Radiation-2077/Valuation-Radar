<p align="center">
  <a href="../runbook.md">简体中文</a>
  &nbsp;|&nbsp;
  <a href="./runbook.md"><strong>English</strong></a>
</p>

# Operations Runbook

This document covers local development startup, health checks, and common failures. See [Quick Start](QUICKSTART.md) for first-time installation, [Dependencies](DEPENDENCIES.md) for version details, and [Codex Skills](CODEX_SKILLS.md) for optional offline skills.

> **Scope:** The project is currently developed and validated primarily for the A-share market and Linux. The commands below primarily target Linux. The AI valuation logic itself is not market-specific, but non-A-share markets and non-Linux environments have not been tested; verify commands such as `date` and SQLite backups for your shell and platform, and use other configurations at your own risk. The project follows a long-term value-investing approach: buy good companies at reasonable or cheap prices and hold them for the long term; it is not intended for short-term speculation.

## Start

Start all development processes from the repository root:

```bash
pnpm dev
```

If dependencies or the database have not been initialized:

```bash
pnpm run bootstrap
pnpm dev
```

To inspect individual process logs, start them separately:

```bash
pnpm dev:api
pnpm dev:web
pnpm dev:worker
pnpm dev:scheduler
```

## Check status

```bash
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/api/v1/schedule
curl -s http://127.0.0.1:8000/api/v1/jobs
curl -s http://127.0.0.1:8000/api/v1/rankings?profile=balanced
```

The web development address is <http://127.0.0.1:5173>, and the API documentation is at <http://127.0.0.1:8000/docs>.

## Refresh market data manually

Select **Refresh quotes now** in the web application's **Update Center**, or call:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/jobs \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: manual-$(date +%s)" \
  -d '{"job_type":"market_refresh","scope":"all"}'
```

Refresh jobs require the worker. When only `pnpm dev:web` is running, jobs remain queued.

Every quote request is recorded in `source_fetch_attempts`, and raw responses are stored under:

```text
storage/source_snapshots/
```

If Tencent is unavailable, the worker tries the approved Sina price fallback only for missing listings. The fallback does not invent PE/PB fields. Use `attempt_ids` in the job details to trace retries and fallback decisions.

## Configure Ask AI

Open **Update Center** and configure the token, chat model, and valuation judgment model in **DeepSeek API direct connection**. Changes apply to the next Ask AI or valuation judgment without restarting the API.

```bash
curl -s http://127.0.0.1:8000/api/v1/ai-settings/deepseek
```

The response exposes only `configured`, `token_hint`, both model names, and timestamps; it never returns the full token. The token file is stored at:

```text
storage/private/deepseek.json
```

Ask AI supports streaming Markdown, deep thinking, web search, on-demand context, cross-instrument lookup, history, and node-level regeneration. New answers record input/output tokens, first-token latency, and output speed. Without a token, the endpoint returns a clear error instead of falling back to another CLI.

## Re-value with AI

Select **Re-value** in the valuation details. The DeepSeek response is validated locally against the schema and business rules before deterministic models, card assembly, and publication validation run. If everything passes, the valuation is published and rankings are rebuilt; failures leave the previous ranking intact.

Check the API token, chat model, and valuation judgment model:

```bash
curl -s http://127.0.0.1:8000/api/v1/ai-settings/deepseek
```

Job logs are stored at:

```text
storage/valuation_work/job-{id}/*/judgment/deepseek.response.json
storage/valuation_work/job-{id}/*/judgment/deepseek.request.json
storage/valuation_work/job-{id}/*/judgment/deepseek.error.log
```

## Prepare a valuation packet

Build a packet from quotes, facts, and source snapshots already stored in the database:

```bash
node scripts/python.mjs -m app.cli valuation prepare \
  --instrument-id 1 \
  --as-of 2026-12-01 \
  --run-id run-20261201-001 \
  --out storage/runs/run-20261201-001
```

If the command exits with code 2, inspect `blocking_errors` in `collection_result.json`; no packet or summary is generated.

Evidence queries:

```bash
node scripts/python.mjs -m app.cli evidence fact --id fact:123
node scripts/python.mjs -m app.cli evidence metric \
  --packet storage/runs/run-20261201-001/valuation_packet.json --id metric:pb
node scripts/python.mjs -m app.cli evidence snippet \
  --snapshot-id snap:456 --locator 'result.data[0].PARENTNETPROFIT'
```

Snippets are capped at 4,000 characters and return `truncated=true` when clipped.

## Database migrations

```bash
pnpm db:migrate
```

To back up the local database manually:

```bash
mkdir -p storage/backups
sqlite3 storage/app.db ".backup storage/backups/app-$(date +%Y%m%d-%H%M%S).db"
```

This command requires the `sqlite3` CLI, which is not needed for ordinary installation.

## Development checks

```bash
pnpm lint
pnpm typecheck
pnpm test
pnpm build
```

End-to-end tests:

```bash
pnpm test:e2e
```

## Common failures

| Symptom | Check |
|---|---|
| Jobs remain queued | Confirm the worker is running and inspect the `jobs` status |
| The page shows stale rankings | Check the job failure reason and connectivity to the Tencent quote source |
| A valuation shows `blocked` | Inspect `error_code` and `attempt_ids`; historical quotes are never reused for the failed valuation |
| The response error is `response_too_large` | Review the `SNAPSHOT_MAX_*_BYTES` settings instead of disabling limits and parsing malformed responses |
| Macro data did not update | Check `updated_at` and `ttl_hours` in `common/`; expired files are diagnostic only |
| A financial fact is `conflicted` | Inspect the two sources' periods, units, and raw locators; never replace it with an average |
| Interim data is treated as annual | Check `period_type`; interim and quarterly reports must remain `ytd`, with TTM derived separately |
| Packet preparation is blocked | Inspect required facts, freshness, conflicts, and snapshot-integrity errors in `collection_result.json` |
| A judgment patch is rejected | Check `base_judgment_sha256`, `packet_sha256`, and whether a protected field was modified |
| A section cache entry is not reusable | Check input hashes, model versions, and `invalidated_at`; do not reuse by section key alone |
| A judgment is blocked | Inspect `llm_task_blocked.json` for evidence refs, hashes, or context scope; no judgment is produced |
| A judgment process attempts network access | Confirm the command includes `sandbox_workspace_write.network_access=false` |
| DeepSeek returns 401/403 | Re-save or clear the token and verify balance, model access, and service status |
| The judgment fails schema validation | Inspect `deepseek.response.json`, `deepseek.error.log`, and the corresponding `ai_runs` record |
| The API is unreachable | Check `127.0.0.1:8000/health` and the `pnpm dev:api` logs |
| The page is unreachable | Check `127.0.0.1:5173` and the `pnpm dev:web` logs |
| A valuation is missing from rankings | Inspect the job's `blocked`/`failed` reason, the run status, and publication-bundle verification |
| Nothing runs on a market holiday | Check the trading calendar and timezone in the schedule settings |
