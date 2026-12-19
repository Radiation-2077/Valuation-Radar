export interface WalkthroughInput {
  key: string;
  label: string;
  display_value: string;
  kind: string;
  evidence?: Record<string, unknown>;
}

export interface WalkthroughStep {
  label: string;
  expression: string;
  result: string;
}

export interface PrimaryWalkthroughModel {
  guide_id: string;
  display_name: string;
  intro: string;
  guide: string;
  inputs: WalkthroughInput[];
  formula: {
    latex: string;
    legend?: Record<string, string>;
    explanation?: string;
  };
  steps: WalkthroughStep[];
}

export interface WalkthroughRange {
  currency: string;
  current_price: number;
  fair_low: number;
  fair_mid: number;
  fair_high: number;
  zone: string;
  conclusion: string;
}

const LEGACY_FORMULA_SYMBOLS: Record<string, string> = {
  fair_price_low: "V_{\\mathrm{low}}",
  fair_price_mid: "V_{\\mathrm{mid}}",
  fair_price_high: "V_{\\mathrm{high}}",
  normalized_eps: "EPS_{\\mathrm{normalized}}",
  fair_pe_low: "PE_{\\mathrm{low}}",
  fair_pe_mid: "PE_{\\mathrm{mid}}",
  fair_pe_high: "PE_{\\mathrm{high}}",
  ev_per_share: "EVPS",
  pev_low: "(P/EV)_{\\mathrm{low}}",
  pev_mid: "(P/EV)_{\\mathrm{mid}}",
  pev_high: "(P/EV)_{\\mathrm{high}}",
  ebitda: "EBITDA",
  debt: "Debt",
  cash: "Cash",
  shares: "Shares",
  multiple_low: "m_{\\mathrm{low}}",
  multiple_mid: "m_{\\mathrm{mid}}",
  multiple_high: "m_{\\mathrm{high}}",
  dividend_current: "D_0",
  dividend_tax_rate: "t",
  required_return: "r",
  growth: "g",
  current_price: "P",
  eps: "EPS",
  growth_pct: "g",
  target_peg: "PEG_{\\mathrm{target}}",
  roe_ttm: "ROE_{\\mathrm{TTM}}",
  effective_roe: "ROE_s",
  fair_ps_low: "PS_{\\mathrm{low}}",
  fair_ps_mid: "PS_{\\mathrm{mid}}",
  fair_ps_high: "PS_{\\mathrm{high}}",
  revenue: "R",
  equity_parent: "E",
  going_concern_pb: "PB_{\\mathrm{going}}",
  liquidation_recovery_pct: "R",
  market_discount: "d",
  survival_probability_low: "p_{\\mathrm{low}}",
  survival_probability_mid: "p_{\\mathrm{mid}}",
  survival_probability_high: "p_{\\mathrm{high}}",
  current_peg: "PEG",
  fair_pe: "PE_{\\mathrm{fair}}",
  fair_price: "V",
  components: "C",
  price: "P",
  nav: "NAV",
  current_value: "x",
  history: "x_i",
};

export function formulaSymbolLatex(symbol: string): string {
  const normalized = symbol.trim();
  const legacy = LEGACY_FORMULA_SYMBOLS[normalized];
  if (legacy) return legacy;
  if (!normalized.includes("_") || /[\\{}]/.test(normalized)) {
    return normalized;
  }
  if (/^[A-Za-z]{1,4}_[A-Za-z0-9]+$/.test(normalized)) {
    return normalized;
  }
  return `\\mathrm{${normalized.replace(/_/g, "\\_")}}`;
}
