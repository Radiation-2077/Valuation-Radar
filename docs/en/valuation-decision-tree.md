<p align="center">
  <a href="../valuation-decision-tree.md">简体中文</a>
  &nbsp;|&nbsp;
  <a href="./valuation-decision-tree.md"><strong>English</strong></a>
</p>

# Decision Tree: From Calibration to Valuation Framework

This document explains how Valuation Radar moves a company from raw information to a publishable valuation. No financial-modeling background is required; two terms are enough to start:

- **Calibration**: determine the asset type, quality profile, required evidence, and allowed ranges for key assumptions.
- **Valuation framework**: after calibration, select the appropriate model and use deterministic software to calculate fair value, margin of safety, and position plans.

The core rule is: **AI may analyze evidence and choose among permitted candidates, but it cannot bypass asset classification, evidence requirements, the model registry, or parameter bounds to calculate a price by itself.**

## 1. Complete decision tree

```text
start valuation
  │
  ├─ Is the asset an ETF?
  │    ├─ yes → explicitly blocked; no unauditable result is produced
  │    └─ no → calibrate the stock
  │
  ├─ Identify industry, company name, and A/H market
  │    ├─ bank → bank quality profile → PB-ROE
  │    ├─ broker → broker quality profile → PB-ROE
  │    ├─ insurer → insurance profile → P/EV when EV exists, otherwise PB-ROE
  │    ├─ cyclical industry → cyclical profile → normalized PE or PB-ROE
  │    └─ stable company → stable profile
  │         ├─ stable, verifiable cash dividend and growth basis → Gordon
  │         ├─ high growth with reliable consensus forecasts → PEG
  │         └─ insufficient dividend/forecast evidence or high-ROE cross-check → PB-ROE
  │
  ├─ Check whether required evidence is complete, current, and conflict-free
  │    ├─ no → blocked; do not run models or publish a new report
  │    └─ yes → freeze the valuation packet
  │
  ├─ Decide whether AI must run again
  │    ├─ first valuation or material change → DeepSeek produces structured judgment
  │    └─ price-only or unchanged input → reuse valid judgment or recalculate models
  │
  ├─ Validate AI output locally
  │    ├─ invalid route, model, assumption, or reference → blocked
  │    └─ valid → run deterministic models
  │
  └─ assemble card, verify sources and formulas, publish atomically
```

## 2. What calibration includes

### 2.1 Asset type and market

The system first determines:

- whether the asset is a stock or ETF;
- whether it is A-share, H-share, or dual-listed A/H;
- its industry and company type;
- whether enough evidence exists to support a valuation route.

If a company has both A and H listings, each market is calculated separately:

- local price and currency;
- local EPS, BPS, dividends, and exchange rate;
- market-specific required return and dividend tax;
- separate fair-value range, margin of safety, and position plan.

The A-share price is never copied directly to the H-share market.

### 2.2 Company type and quality profile

The **valuation route** decides which model family applies. The **quality profile** decides which dimensions evaluate the company.

| Company type | Typical identification | Quality profile | Main valuation framework |
|---|---|---|---|
| **Bank** | Industry or name contains `银行` | Bank dimensions: asset quality, capital and provisions, profitability, funding and liquidity, customer base and franchise | PB-ROE |
| **Broker** | Industry or name contains `证券`, `券商`, or `资本市场` | Broker dimensions: revenue mix, capital efficiency, risk control, clients and channels, business resilience | PB-ROE |
| **Insurer** | Industry or name contains `保险`, `人寿`, `财险`, `平安`, and similar terms | Insurance dimensions: new business value, solvency, investment-asset quality, underwriting profitability, distribution and brand | P/EV when per-share EV exists; otherwise PB-ROE |
| **Cyclical** | Coal, oil, chemicals, steel, nonferrous metals, shipping, real estate, agriculture, and similar industries | Cyclical dimensions: cost and resources, through-cycle return, financial safety, asset quality, capital allocation | Normalized PE or PB-ROE |
| **Stable** | Companies outside the above groups with relatively stable operations and demand | Stable dimensions: earnings quality, capital return, balance sheet, competitive advantage, operating resilience | Gordon, PEG, or PB-ROE |
| **ETF** | Fund product | ETF quality template pending | Blocked |

Industry and company name first produce candidate routes, which are then checked against collected evidence. If the final model is not permitted for the selected route, validation rejects it.

### 2.3 Evidence calibration

Before entering a model, required facts must satisfy all of the following:

- traceability to a raw source and exact reporting period;
- consistent units and meaning, so quarterly year-to-date figures are not treated as annual figures;
- cross-checks for key financial metrics;
- current quotes, financials, and macro data within policy limits;
- conflicts for the same reporting period are retained and block publication;
- raw response snapshots exist, are intact, and match their hashes.

Incomplete data is never filled with `0`, an industry average, or an AI guess.

## 3. How the valuation framework is selected

### 3.1 Banks and brokers: PB-ROE

This framework fits because:

- book equity is the capital base that continuously generates profit;
- ROE, long-term growth, and required return determine a fair P/B;
- fair P/B multiplied by book value per share gives fair price.

Core formulas:

```text
fair P/B = (ROE - long-term growth) / (required return - long-term growth)
fair price = fair P/B × book value per share
```

### 3.2 Insurers: P/EV first, PB-ROE as fallback

Insurer profit and equity are affected by reserves, investment assets, and long-term assumptions. When comparable per-share EV is available, the P/EV sensitivity framework takes priority. PB-ROE is used only when reliable EV is unavailable.

### 3.3 Cyclicals: normalized PE and PB-ROE

Peak and trough profits cannot be extrapolated directly. The system:

- uses through-cycle normalized earnings or normalized ROE;
- determines a fair PE in context of historical valuation ranges;
- switches to PB-ROE for asset-heavy, strongly cyclical businesses or highly volatile earnings;
- does not treat one boom-year growth rate as long-term growth.

### 3.4 Stable companies: Gordon, PEG, and PB-ROE

Stable companies are selected by evidence:

- **Gordon dividend discount**: stable, verifiable cash dividends, with long-term growth below required return;
- **PEG**: positive growth and reliable consensus forecasts, used to compare growth with valuation;
- **PB-ROE**: insufficient dividend or forecast evidence, or a high-ROE cross-check against book value.

A stable company may run two candidate models as a cross-check, provided both pass the same evidence and assumption checks.

## 4. Default calibration boundaries

Defaults create an auditable baseline. They are not buy/sell instructions and are not copied from a single institution's forecast.

### 4.1 Required return

| Type | A-share required-return floor | Reason |
|---|---:|---|
| Bank | 11.5% | Higher buffer for asset quality, credit cost, and net-interest-margin risk |
| Non-bank financials, stable, cyclical | 9.0% | Based on the risk-free rate and long-term equity risk premium |

H shares use a separate rule:

```text
H-share required return = A-share required return + H-share risk premium
```

- The H-share premium is limited to `1.0%–2.0%`, with a `1.0%` default.
- H-share dividend tax is normally handled separately at `20%`.
- Obsolete or invalid legacy fields do not participate in current calculations.

### 4.2 Long-term growth and multiple bounds

| Type | Long-term growth range | Main parameter bounds |
|---|---:|---|
| Bank | 3%–4% | PB-ROE |
| Broker | 3%–5% | PB-ROE |
| Insurer | 3%–4% | P/EV 0.4–1.8 |
| Stable | 3%–6% | Gordon, PEG, or PB-ROE |
| Cyclical | 2%–5% | Normalized PE uses company history; default reference range is 6–25× |

High-ROE companies may exceed 30%, while `normalized_roe` and `sustainable_roe` retain protective bounds of `0%–100%` to reject obvious anomalies. If AI returns an out-of-range value, the job is blocked instead of silently clipping the value and continuing.

## 5. AI responsibilities in the decision tree

AI primarily:

- summarizes the main business, profit logic, moat, and key risks;
- judges industry stage, quality profile, and applicable route using evidence;
- selects one or more models from the permitted list;
- proposes long-term growth, required return, and valuation multiples with cited evidence;
- writes user-facing conclusions, risks, and position-trigger conditions.

AI cannot:

- create or modify valuation formulas;
- bypass required facts, source-conflict checks, or freshness limits;
- directly write final fair prices, position plans, or rankings;
- select a model unsupported by the current route;
- disguise a default value as a confirmed result when evidence is missing.

## 6. What deterministic models calculate

After validation, local software calculates:

- fair-value range and midpoint;
- current margin of safety;
- expected return from dividends, growth, foreign exchange, and valuation repair;
- tiered position plans and trigger prices;
- maximum drawdown and downside scenarios;
- A/H cross-market premium and currency translation;
- comparison metrics needed for rankings.

Each result is recorded with its formula version, inputs, and intermediate steps for later replay and verification.

## 7. User simulation and formal publication

In valuation details, users may adjust long-term growth, required return, expected-return components, fair PE/P/EV ranges, or stress prices:

- changes recalculate deterministic models on the current frozen packet;
- the page immediately shows simulated conclusions and model changes;
- simulation never overwrites published reports or changes rankings;
- formal revaluation must pass the complete evidence, judgment, model, and publication checks again.

## 8. Reading the result

A published report normally contains:

| Section | Question answered |
|---|---|
| Fair range and midpoint | Approximately how much is the company worth now? |
| Margin of safety | How cheap or expensive is the current price relative to fair value? |
| Quality score | How strong are earnings, capital return, asset quality, competitiveness, and resilience? |
| Expected return | Does future return come from dividends, growth, currency, or valuation repair? |
| Position plan | At what price to start buying, and what condition applies to each tier? |
| Risks | Which factors could invalidate the current conclusion? |
| A/H comparison | What are the prices, exchange rates, after-tax dividends, and relative premium in each market? |
| Evidence and calculation | Where did each number come from, and which assumptions and formulas were used? |

The same decision tree applies to every valuation, so results across time remain comparable on the same basis. When markets, financial reports, or assumptions change, the results should also change.

## 9. Boundaries and reminders

- The current release prioritizes A-share and H-share companies; full ETF valuation is not yet open.
- When evidence is missing, sources conflict, or judgment validation fails, the system blocks publication instead of producing a seemingly complete result.
- Default parameters and model bounds are research baselines, not return guarantees.
- Final decisions should still consider personal risk tolerance, portfolio structure, and independent judgment.
