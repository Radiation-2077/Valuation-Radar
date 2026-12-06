# System architecture

> The project has one valuation implementation. The legacy card generator, legacy importer, shadow audit path, and compatibility branches have been removed.

## Processes

| Process | Responsibility |
|---|---|
| `web` | Vue 3 ranking, valuation detail, jobs, and publication status |
| `api` | FastAPI queries, job submission, and Ask Codex conversations |
| `scheduler` | Creates idempotent update jobs from the trading calendar |
| `worker` | Runs quote refreshes, evidence refreshes, and valuations |

## Runtime data

```text
storage/app.db                 SQLite runtime database
storage/source_snapshots/      content-addressed source responses
storage/runs/                  verified publication bundles
storage/valuation_work/       temporary valuation artifacts
storage/explanations/          Ask Codex context and output
```

A `published` report and run are created only after packet, judgment, model, trace, card, and source snapshots pass publication verification; instrument metadata and rankings update in the same transaction.

## Update and valuation tasks

`instrument_data_refresh` updates market and company evidence without running valuation or modifying rankings.

`valuation_refresh` uses one chain:

1. Build a quality-gated packet from stored evidence.
2. Compare it with the previous published run.
3. Run no-network judgment when required.
4. Run analysis and deterministic market models.
5. Assemble schema 1.2 and presentation 2.0.
6. Write and verify the bundle.
7. Publish the report and run, update instrument metadata, and rebuild rankings atomically.

## Required return

Only `required_return_a`, `h_share_premium`, and `required_return_h` are used. The A-share baseline is 11.5% for banks and 9.0% for non-bank financials, stable businesses, and cyclicals; the H-share premium is 1.0%; the H-share required return is their sum. The old `required_return` assumption is ignored everywhere.

These required returns are explicit market assumptions. They are not financial facts or fully itemized CAPM results. Ask Codex must say whether a value is calculated or assumed, its recorded basis, whether it is merely a policy baseline, and how it affects the result.

## Ask Codex

Ask Codex uses the read-only `valuation-explain` skill with network disabled. It expands selected models to their `input_refs`, expands assumptions to their `evidence_refs`, and resolves macro and quote references into readable names and values.

Visible prose must not contain internal references or implementation field names. References remain in hidden audit fields only. Simple questions receive concise direct answers; reasonableness checks are reserved for explicit reliability questions.

## Runtime reset

Test data can be discarded and the empty database recreated with:

```bash
pnpm db:migrate
```

Old databases are not migrated or backfilled with compatibility data.
