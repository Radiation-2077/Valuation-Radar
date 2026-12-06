# Explanation contract

## Supported modes

- `result_trace`: explain how a selected result follows from its input references and model nodes.
- `method`: explain why the selected valuation method fits this asset and path, its limits, and plausible alternatives already supplied in context.
- `data_quality`: explain freshness, source fallback, crosschecks, units, periods, and unresolved omissions.
- `assumption_review`: explain where an assumption came from, how it affects the result, and which evidence supports or challenges it.
- `reasonableness`: assess internal consistency and evidence support without claiming independent verification.
- `what_if`: explain a supplied deterministic simulation only; never calculate a new scenario in prose.

## Output rules

- `direct_answer` answers the user's question in one or two short paragraphs.
- Internal references belong only in `refs`; prose must not contain `fact:`, `model:`, `assumption:`, `context`, or field names.
- For a simple “why” question, return zero sections when the direct answer is sufficient, or at most two short sections that add new information.
- Explain assumptions directly: calculated fact versus chosen assumption, recorded basis, typicality, and effect on the model.
- Every section must cite at least one supplied reference relevant to its claim.
- `reasonableness_checks` must identify the check and whether evidence passed, warned, failed, could not be assessed, or blocked.
- Mention missing evidence only when it materially prevents answering the user's question.
- Suggested follow-ups must remain within the selected instrument and run.
- Use `fully_grounded` only when every material number and conclusion maps to supplied context.
- Use `partially_grounded` when evidence is incomplete but the answer still safely explains what is known.
- Use `blocked` when the selected reference, run binding, evidence hash, or required simulation is absent.

## Prohibited behavior

- Do not expose hidden reasoning or chain-of-thought; provide concise auditable explanation steps instead.
- Do not silently use a newer run for a message bound to an older run.
- Do not turn a qualitative judgment into a fact.
- Do not convert a conditional interpretation into a recommendation.
