import { describe, expect, it } from "vitest";

import { formulaSymbolLatex } from "@/lib/valuation-walkthrough";

describe("formulaSymbolLatex", () => {
  it("converts legacy field names into readable formula symbols", () => {
    expect(formulaSymbolLatex("normalized_eps")).toBe(
      "EPS_{\\mathrm{normalized}}",
    );
    expect(formulaSymbolLatex("fair_price_high")).toBe(
      "V_{\\mathrm{high}}",
    );
  });

  it("keeps canonical LaTeX and escapes unknown field names", () => {
    expect(formulaSymbolLatex("EPS_{normalized}")).toBe(
      "EPS_{normalized}",
    );
    expect(formulaSymbolLatex("P_i")).toBe("P_i");
    expect(formulaSymbolLatex("PE_i")).toBe("PE_i");
    expect(formulaSymbolLatex("custom_field")).toBe(
      "\\mathrm{custom\\_field}",
    );
  });
});
