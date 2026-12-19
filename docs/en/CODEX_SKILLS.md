<p align="center">
  <a href="../CODEX_SKILLS.md">简体中文</a>
  &nbsp;|&nbsp;
  <a href="./CODEX_SKILLS.md"><strong>English</strong></a>
</p>

# Optional Codex Skills for Manual Offline Research

The application runtime no longer invokes Codex and does not read `.codex/skills/`. These two versioned Skills are retained only for manual offline research, sampling reviews, and development comparisons:

| Skill | Path | Responsibility |
|---|---|---|
| `value-investing` | `.codex/skills/value-investing/` | Gather evidence, value an instrument, and generate and validate schema 1.2 valuation cards |
| `investment-ranking` | `.codex/skills/investment-ranking/` | Read valuation cards and generate offline ranking JSON for three risk preferences |

See the official Codex Skill documentation at <https://developers.openai.com/codex/skills>. This guide only explains how to make a manually launched CLI discover these two Skills; deploying and using the web application does not require them.

> **Scope:** The instructions below primarily target Linux. The AI valuation logic is not market-specific, but non-A-share markets and non-Linux environments have not been tested; verify them yourself and use them at your own risk. The project follows a long-term value-investing approach: buy good companies at reasonable or cheap prices and hold them for the long term; it is not intended for short-term speculation.

## 1. Project-level Skills

Both Skills are already versioned in `.codex/skills/` and do not need to be installed again inside the repository.

The Codex entry file must be named `SKILL.md`, and the directory name must match `name` in the frontmatter. Normally, `$CODEX_HOME` does not need to be changed.

## 2. Install for the current development account

To invoke Codex manually from any directory, link both repository Skills into the current development account's global Skill directory:

```bash
mkdir -p "$HOME/.codex/skills"

ln -sfn "$PWD/.codex/skills/value-investing" \
  "$HOME/.codex/skills/value-investing"
ln -sfn "$PWD/.codex/skills/investment-ranking" \
  "$HOME/.codex/skills/investment-ranking"
```

Run these commands from the repository root so `$PWD` expands to the current repository path. If the target already contains a real directory rather than a symbolic link, `ln` exits safely. Inspect and move the old directory before retrying.

Symbolic links use the latest repository version immediately after switching branches or running `git pull`, without copying files again.

Install both Skills together. `investment-ranking` loads schemas and validation scripts from the adjacent `value-investing` directory; installing only one can break offline ranking or validation paths.

## 3. Prepare for manual use

See the official documentation for Codex CLI installation: <https://developers.openai.com/codex/>.

```bash
codex --version
codex login
codex login status
```

Manual CLI use relies on the current account's Codex login state. Never write `$CODEX_HOME`, `auth.json`, shell history, or exported tokens into the repository or logs. The web application does not use the Codex login state and no longer has a `CODEX_BINARY` setting.

## 4. Verify the installation

```bash
test -f "$PWD/.codex/skills/value-investing/SKILL.md"
test -f "$PWD/.codex/skills/investment-ranking/SKILL.md"
test -f "$HOME/.codex/skills/value-investing/SKILL.md"
test -f "$HOME/.codex/skills/investment-ranking/SKILL.md"
```

The project schema validation script depends on `jsonschema` from `.venv`:

```bash
node scripts/python.mjs .codex/skills/value-investing/scripts/scorecard.py list \
  --dir schemas/value-investing/examples
```

`card-v1.2.example.json` should appear. Then invoke the Skill explicitly in Codex:

```text
Use $value-investing to produce a complete valuation for the test instrument and output a schema 1.2 valuation card.
```

Backend jobs do not read or invoke `value-investing`; this Skill affects only manual Codex conversations.

## 5. Modify a Skill

| Change | File |
|---|---|
| Trigger description, main workflow, and hard output rules | `SKILL.md` |
| Canonical valuation-card schema | `schemas/value-investing/card-v1.2.schema.json` |
| Presentation contract and reference material | `references/` |
| Validation, scoring, and cache scripts | `scripts/` |
| Display name and default prompt | `agents/openai.yaml` |

No recompilation is needed after changing `SKILL.md` or `references/`. Symbolic-link installations read the new files directly.

The Skills and web backend both consume `schemas/value-investing/card-v1.2.schema.json`. When changing the schema, scoring fields, or presentation blocks, also run:

```bash
pnpm test:api
pnpm test:web
pnpm typecheck
```

Candidate cards are published directly after Python validation, lineage verification, and publication-bundle verification. These deterministic checks establish integrity and auditability; they do not replace investment judgment.

## 6. Troubleshooting

| Symptom | Check |
|---|---|
| `Not logged in` | Run `codex login`, then `codex login status` |
| `$value-investing` cannot be found | Check `$HOME/.codex/skills`, the `SKILL.md` filename, and frontmatter |
| Only `value-investing` is found | Install `investment-ranking` as well and keep both directories adjacent |
| Skills do not update after switching branches | Confirm the global paths are symbolic links into the current repository |
| A Skill script reports missing `jsonschema` | Use `node scripts/python.mjs` and rerun `pnpm run bootstrap` |
| Codex has no network access | Check the proxy, DNS, and CA configuration; first try `https://qt.gtimg.cn/q=sh600941` |

Skills can discover and read files and may gather evidence online according to their workflows. Install only Skills you have reviewed and keep Codex inside the `workspace-write` sandbox.
