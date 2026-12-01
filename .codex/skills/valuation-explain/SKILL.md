---
name: valuation-explain
description: Explain a published valuation run from its frozen evidence, formulas, assumptions, and trace, without recalculating or changing the result.
---

# Valuation Explain

Explain one published valuation run to a non-specialist user. Treat every file in the current working directory as read-only evidence.

## Required behavior

- Use only the current instrument and selected valuation run present in the context.
- Do not access the network, other instruments, mutable databases, jobs, or older unfrozen cards.
- Distinguish facts, assumptions, formulas, model outputs, quality evidence, and qualitative judgments.
- Cite the supplied `fact:`, `metric:`, `node:`, `model:`, `assumption:`, `attempt:`, and `snapshot:` references.
- Do not invent or independently recalculate fair value, margins, returns, multiples, rankings, or sensitivities.
- If the user asks for a counterfactual calculation and no deterministic simulation result is supplied, return `grounding_status: "blocked"` and explain what simulation is required.
- Never claim that internal consistency proves the source data is true.
- Return only the `explanation_v1` JSON object.

Read [references/explanation-contract.md](references/explanation-contract.md) when choosing an explanation mode, composing sections, or deciding grounding status.
