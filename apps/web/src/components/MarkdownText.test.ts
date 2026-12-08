// @vitest-environment jsdom

import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import MarkdownText from "@/components/MarkdownText.vue";

describe("MarkdownText", () => {
  it("renders emphasis, bullets and safe external links", () => {
    const wrapper = mount(MarkdownText, {
      props: {
        text: "**黄金**\n\n• 第一条\n• 第二条\n\nhttps://example.com/source",
      },
    });

    expect(wrapper.find("strong").text()).toBe("黄金");
    expect(wrapper.findAll("li")).toHaveLength(2);
    const link = wrapper.find("a");
    expect(link.attributes("href")).toBe("https://example.com/source");
    expect(link.attributes("target")).toBe("_blank");
    expect(link.attributes("rel")).toBe("noopener noreferrer");
  });

  it("escapes raw HTML from model output", () => {
    const wrapper = mount(MarkdownText, {
      props: {
        text: '<script>alert("x")</script>',
      },
    });

    expect(wrapper.find("script").exists()).toBe(false);
    expect(wrapper.text()).toContain('<script>alert("x")</script>');
  });
});
