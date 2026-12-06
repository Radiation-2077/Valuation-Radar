// @vitest-environment jsdom

import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import IndustryCycleChart from "@/components/IndustryCycleChart.vue";

describe("IndustryCycleChart", () => {
  it("marks the current point on the cycle curve", () => {
    const wrapper = mount(IndustryCycleChart, {
      props: { position: 55, phase: "pullback", direction: "down" },
    });

    expect(wrapper.find(".cycle-current-point").attributes("cx")).toBe("550");
    expect(Number(wrapper.find(".cycle-current-point").attributes("cy"))).toBeCloseTo(
      44.4,
      1,
    );
    expect(wrapper.find(".cycle-stop--peak").exists()).toBe(true);
    expect(wrapper.find(".cycle-stop--trough").exists()).toBe(true);
    expect(wrapper.findAll(".cycle-extreme").map((item) => item.text())).toEqual([
      "低谷",
      "顶峰",
      "低谷",
    ]);
    expect(wrapper.find(".industry-cycle-chart").text()).not.toContain("回升");
    expect(wrapper.find(".industry-cycle-chart").text()).not.toContain("放缓");
    expect(wrapper.attributes("aria-label")).toContain("当前高位回落");
    expect(wrapper.attributes("aria-label")).toContain("方向下行");
    expect(wrapper.find(".cycle-current-callout").text()).toBe("当前：↓ 高位回落");
  });

  it("clamps positions to the supported range", () => {
    const wrapper = mount(IndustryCycleChart, {
      props: { position: 120, phase: "downswing", direction: "down" },
    });

    expect(wrapper.attributes("data-position")).toBe("100");
    expect(wrapper.attributes("data-phase")).toBe("downswing");
    expect(wrapper.find(".cycle-current-point").attributes("cx")).toBe("1000");
  });

  it("draws one full trough-peak-trough cosine period", () => {
    const wrapper = mount(IndustryCycleChart, {
      props: { position: 50, phase: "pullback", direction: "down" },
    });
    const points = wrapper
      .find(".cycle-curve")
      .attributes("points")
      ?.split(" ")
      .map((point) => point.split(",").map(Number));

    expect(points?.[0]?.[1]).toBeCloseTo(220);
    expect(points?.[25]?.[1]).toBeCloseTo(130);
    expect(points?.[50]?.[1]).toBeCloseTo(40);
    expect(points?.[75]?.[1]).toBeCloseTo(130);
    expect(points?.[100]?.[1]).toBeCloseTo(220);
    expect(wrapper.find(".cycle-current-point").attributes("cy")).toBe("40");
  });

  it("places downswing on the descending half of the curve", () => {
    const wrapper = mount(IndustryCycleChart, {
      props: { position: 82, phase: "downswing", direction: "down" },
    });
    const points = wrapper
      .find(".cycle-curve")
      .attributes("points")
      ?.split(" ")
      .map((point) => point.split(",").map(Number));

    expect(points?.[80]?.[1]).toBeLessThan(points?.[82]?.[1] ?? 0);
    expect(points?.[82]?.[1]).toBeLessThan(points?.[90]?.[1] ?? 0);
    expect(Number(wrapper.find(".cycle-current-point").attributes("cy"))).toBeCloseTo(
      168.32,
      1,
    );
  });

  it("does not invent a cycle direction when the card omits it", () => {
    const wrapper = mount(IndustryCycleChart, {
      props: { position: 60 },
    });

    expect(wrapper.find(".cycle-current-callout").text()).toBe("当前：状态未判定");
    expect(wrapper.find(".cycle-chart-head strong").text()).toBe(
      "方向未判定 · 状态未判定",
    );
  });
});
