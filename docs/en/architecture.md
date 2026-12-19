# System architecture

> The project has one valuation implementation. The legacy card generator, legacy importer, shadow audit path, and compatibility branches have been removed.

## Processes

| Process | Responsibility |
|---|---|
| `web` | Vue 3 ranking, valuation detail, jobs, and publication status |
| `api` | FastAPI queries, job submission, and direct Ask AI conversations |
| `scheduler` | Creates idempotent update jobs from the trading calendar |
| `worker` | Runs quote refreshes, evidence refreshes, and valuations |

## Runtime data

```text
storage/app.db                 SQLite runtime database
storage/source_snapshots/      content-addressed source responses
storage/runs/                  verified publication bundles
storage/valuation_work/       temporary valuation artifacts
storage/explain_runs/          Ask AI context, stream metrics, and output
storage/private/               DeepSeek API token saved from the Update Center
```

A `published` report and run are created only after packet, judgment, model, trace, card, and source snapshots pass publication verification; instrument metadata and rankings update in the same transaction.

## Update and valuation tasks

`instrument_data_refresh` updates market and company evidence without running valuation or modifying rankings.

`valuation_refresh` uses one chain:

1. Build a quality-gated packet from stored evidence.
2. Compare it with the previous published run.
3. Generate a judgment through DeepSeek JSON mode and validate it locally against the full schema when required.
4. Run analysis and deterministic market models.
5. Assemble schema 1.2 and presentation 2.0.
6. Write and verify the bundle.
7. Publish the report and run, update instrument metadata, and rebuild rankings atomically.

## Required return

Only `required_return_a`, `h_share_premium`, and `required_return_h` are used. The A-share baseline is 11.5% for banks and 9.0% for non-bank financials, stable businesses, and cyclicals; the H-share premium is constrained to 1.0%–2.0% with a 1.0% default, and the H-share required return is their sum. The old `required_return` assumption is ignored everywhere.

These required returns are explicit market assumptions. They are not financial facts or fully itemized CAPM results. Ask AI must say whether a value is calculated or assumed, its recorded basis, whether it is merely a policy baseline, and how it affects the result.

## Ask AI

Ask AI and valuation judgments both connect directly to the official DeepSeek Chat Completions API. They share one backend-private token but configure separate chat and judgment models. If no token is configured, the API returns a clear error instead of falling back to another CLI.

Valuation judgments disable tools and web search and inline all evidence within the token budget. Requests use JSON mode, and responses pass JSON Schema, evidence-reference, model-admission, and assumption-bound checks locally. Structurally invalid responses get at most two attempts in total (one retry); semantic validation failures become auditable diagnostics and never enter model calculation or publication.

The token is saved by the Update Center into a backend-private file, and the API exposes only a masked suffix. Conversations are persisted per instrument and shared by A/H pages. Users can start a new chat, continue history, regenerate from any user node, or delete the whole conversation.

Context is retrieved per question instead of injecting the full valuation package every time. Retrieval covers current-run financial facts, assumptions, model formulas, calculation outputs, quality dimensions, and scoring rules. When a question names another instrument or code, the server may attach that instrument's latest published summary.

Ask AI deep thinking uses DeepSeek reasoning mode. Web search declares the server-side `deepseek_web_search` tool and lets the model decide when to search; combined deep-thinking and web-search requests use deep search. Valuation judgments enable high reasoning effort to improve model selection and assumption quality. Sources remain with the answer.

Answers stream as Markdown with raw HTML disabled. Visible prose must not contain internal references or implementation field names. The backend persists input/output tokens, first-token latency, and stream duration, which the UI uses for output-speed and conversation metadata.

## Runtime reset

Test data can be discarded and the empty database recreated with:

```bash
pnpm db:migrate
```

Old databases are not migrated or backfilled with compatibility data.
