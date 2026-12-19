export const CHART_COLORS = {
  green: "#78c7a8",
  blue: "#73b0e2",
  purple: "#a994e0",
  gold: "#e3b75f",
  red: "#e97f6d",
} as const;

export const POSITION_TIER_COLORS = [
  "#d97757",
  CHART_COLORS.blue,
  CHART_COLORS.gold,
  CHART_COLORS.green,
] as const;

export const RETURN_SOURCE_COLORS = {
  dividend: "#78c7a8",
  growth: "#e7a86c",
  valuation: "#e3b75f",
  fx: "#a994e0",
  negative: "#e97f6d",
} as const;

export function segmentTooltip() {
  return {
    trigger: "item" as const,
    backgroundColor: "#1f1e1d",
    borderColor: "rgba(250,249,245,.18)",
    textStyle: { color: "#faf9f5" },
  };
}

export function segmentEmphasis() {
  return {
    focus: "series" as const,
    itemStyle: {
      borderColor: "#faf9f5",
      borderWidth: 2,
      shadowBlur: 14,
      shadowColor: "rgba(250, 249, 245, 0.32)",
    },
  };
}

export function segmentBlur() {
  return {
    itemStyle: { opacity: 0.45 },
  };
}

export function returnSourceColor(label: string, fallback: string): string {
  if (label.includes("股息")) return RETURN_SOURCE_COLORS.dividend;
  if (label.includes("增长")) return RETURN_SOURCE_COLORS.growth;
  if (label.includes("估值")) {
    return /[−-]/.test(label)
      ? RETURN_SOURCE_COLORS.negative
      : RETURN_SOURCE_COLORS.valuation;
  }
  return fallback;
}
