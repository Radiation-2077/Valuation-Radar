export interface ChartThemeColors {
  text: string;
  muted: string;
  surface: string;
  labelBackground: string;
  labelText: string;
  track: string;
  border: string;
  accent: string;
  warm: string;
  red: string;
  blue: string;
  green: string;
  purple: string;
  neutral: string;
}

export function chartThemeColors(): ChartThemeColors {
  const root = document.documentElement;
  const style = getComputedStyle(root);
  const light = root.dataset.theme === "light";
  const value = (name: string, fallback: string) =>
    style.getPropertyValue(name).trim() || fallback;
  return {
    text: value("--ui-text-strong", light ? "#2b2824" : "#faf9f5"),
    muted: value("--ui-chart-muted", light ? "#67625b" : "#b0aea5"),
    surface: value("--ui-surface", light ? "#faf9f5" : "#1a1918"),
    labelBackground: value(
      "--ui-chart-label-bg",
      light ? "rgba(255,253,249,.97)" : "rgba(31,30,29,.96)",
    ),
    labelText: value("--ui-chart-label-text", light ? "#2b2824" : "#faf9f5"),
    track: value(
      "--ui-chart-track",
      light ? "rgba(70,60,48,.10)" : "rgba(250,249,245,.11)",
    ),
    border: value(
      "--ui-line",
      light ? "rgba(70,60,48,.13)" : "rgba(250,249,245,.15)",
    ),
    accent: value("--ui-chart-accent", "#d97757"),
    warm: value(
      "--ui-chart-gold",
      light ? "#d1a451" : "#e3b75f",
    ),
    red: value("--ui-chart-red", light ? "#dd7967" : "#e97f6d"),
    blue: value("--ui-chart-blue", light ? "#5e9ed8" : "#73b0e2"),
    green: value(
      "--ui-chart-green",
      light ? "#5db99c" : "#70cfa7",
    ),
    purple: value(
      "--ui-chart-purple",
      light ? "#8f83d4" : "#a994e0",
    ),
    neutral: value(
      "--ui-chart-neutral",
      light ? "#98938b" : "#8e8c85",
    ),
  };
}

export function observeChartTheme(render: () => void): () => void {
  const observer = new MutationObserver(render);
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-theme"],
  });
  return () => observer.disconnect();
}
