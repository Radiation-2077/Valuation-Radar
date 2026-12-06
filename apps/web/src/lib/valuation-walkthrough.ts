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
