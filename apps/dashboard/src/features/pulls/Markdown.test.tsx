import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Markdown } from "./Markdown";
import { countTasks } from "./diff";

describe("Markdown", () => {
  it("renders headings, lists, task checklists, tables, code blocks, and suggestions", () => {
    const body = [
      "## What changed",
      "",
      "Added **PR detail view** with `diff` support and [docs](https://example.test/docs).",
      "",
      "- [x] Backend endpoint",
      "- [ ] Polish animations",
      "",
      "| Metric | Value |",
      "| --- | --- |",
      "| Files | 4 |",
      "",
      "```suggestion",
      "return true;",
      "```",
    ].join("\n");

    expect(countTasks(body)).toEqual({ done: 1, total: 2 });
    render(<Markdown text={body} />);
    expect(screen.getByText("What changed")).toBeVisible();
    expect(screen.getByText("PR detail view").tagName).toBe("STRONG");
    expect(screen.getByRole("link", { name: "docs" })).toHaveAttribute(
      "href",
      "https://example.test/docs",
    );
    expect(screen.getByText("Backend endpoint")).toBeVisible();
    expect(screen.getByText("Suggested change")).toBeVisible();
    expect(screen.getByText("return true;")).toBeVisible();
    expect(screen.getByRole("table")).toBeVisible();
  });

  it("renders CodeRabbit and Codesmith review HTML cleanly without raw tags or comments", () => {
    const botComment = [
      "<!-- coderabbit-ai-generated:v1 -->",
      "<!-- review_stack_entry_start -->",
      '<a href="https://app.coderabbit.ai/change-stack/acme/app/pull/485?a=1&amp;b=2"><picture><source media="(prefers-color-scheme: dark)" srcset="https://example.test/dark.svg"><img src="https://example.test/light.svg" alt="Explain Change →" height="32"></picture></a>',
      "<!-- review_stack_entry_end -->",
      '<picture><source media="(prefers-color-scheme: dark)" srcset="https://example.test/r-dark.svg"><img src="https://example.test/r.svg" alt="Low merge risk · Level 2 of 5"></picture>',
      "",
      "<details>",
      "<summary><strong>Pre-merge checks: <sup><picture><img alt=\"Passed\" src=\"https://example.test/p.svg\"></picture></sup> 4</strong></summary>",
      "<dl><dd><br>",
      "",
      "| Check | Explanation |",
      "| :- | :- |",
      "| ![Passed](https://example.test/p.svg)&nbsp;Title check | Related to PR `#482` |",
      "",
      "<ol>",
      '<li><a href="https://app.coderabbit.ai/finding/1">Keep shift window intact.</a><!-- actionable-inline:abc --></li>',
      "</ol>",
      "</dd></dl>",
      "</details>",
      "",
      "Verify had a problem on its side\\.",
      "- [ ] <!-- {\"checkboxId\":\"abc\"} --> Ask CodeRabbit to fix",
      "- Repository: [WrazyAI/work-os](<https://github.com/WrazyAI/work-os>)",
      '<sup><a href="https://app.blacksmith.sh/pr/485">Open in [code]smith</a> · Tag <code>@codesmith</code></sup>',
    ].join("\n");

    const { container } = render(<Markdown text={botComment} />);

    // HTML comments are completely stripped.
    expect(container.textContent).not.toContain("coderabbit-ai-generated");
    expect(container.textContent).not.toContain("checkboxId");
    expect(container.textContent).not.toContain("actionable-inline");

    // Linked <picture> renders as a clean clickable badge link, decoding &amp;.
    const explainLink = screen.getByRole("link", { name: "Explain Change →" });
    expect(explainLink).toHaveAttribute(
      "href",
      "https://app.coderabbit.ai/change-stack/acme/app/pull/485?a=1&b=2",
    );
    expect(screen.getByText("Low merge risk · Level 2 of 5")).toBeVisible();

    // Collapsible <details> + GFM 1-dash table + HTML <ol><li> render structurally.
    expect(container.querySelector("details.md-details")).not.toBeNull();
    expect(container.querySelector("table")).not.toBeNull();
    expect(screen.getByRole("link", { name: "Keep shift window intact." })).toHaveAttribute(
      "href",
      "https://app.coderabbit.ai/finding/1",
    );

    // Escaped punctuation, angle-bracket links, and nested [code]smith links render cleanly.
    expect(screen.getByText("Verify had a problem on its side.")).toBeVisible();
    expect(screen.getByText("Ask CodeRabbit to fix")).toBeVisible();
    expect(screen.getByRole("link", { name: "WrazyAI/work-os" })).toHaveAttribute(
      "href",
      "https://github.com/WrazyAI/work-os",
    );
    expect(screen.getByRole("link", { name: "Open in [code]smith" })).toHaveAttribute(
      "href",
      "https://app.blacksmith.sh/pr/485",
    );
    expect(screen.getByText("@codesmith").tagName).toBe("CODE");

    // External <img> elements are never created (preserving strict CSP img-src 'self' data:).
    expect(container.querySelector("img")).toBeNull();
  });

  it("preserves HTML comments and tags literally inside fenced code blocks", () => {
    const code = "```html\n<!-- keep comment -->\n<details><summary>raw</summary></details>\n```";
    const { container } = render(<Markdown text={code} />);
    expect(container.querySelector("details")).toBeNull();
    expect(container.querySelector("pre")?.textContent).toContain("<!-- keep comment -->");
    expect(container.querySelector("pre")?.textContent).toContain("<details>");
  });

  it("adds a one-click copy button and syntax highlighting to fenced code and suggestion blocks", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    const body = [
      "```ts",
      "const retries = 3;",
      "```",
      "",
      "```suggestion",
      "const retries = 5;",
      "```",
    ].join("\n");
    const { container } = render(<Markdown text={body} />);
    expect(container.querySelector(".tok-keyword")?.textContent).toBe("const");
    expect(container.querySelector(".tok-number")?.textContent).toBe("3");

    const buttons = screen.getAllByRole("button", { name: "Copy code" });
    expect(buttons).toHaveLength(2);
    await user.click(buttons[0]);
    expect(writeText).toHaveBeenCalledWith("const retries = 3;");
    await user.click(buttons[1]);
    expect(writeText).toHaveBeenCalledWith("const retries = 5;");
  });

  it("never executes or injects unsafe HTML, scripts, iframes, or javascript links", () => {
    const hostile =
      'Hello <script>window.pwned=1</script> <iframe src="https://evil.test"></iframe> <a href="javascript:alert(1)">bad</a> and [click](javascript:alert(1))';
    const { container } = render(<Markdown text={hostile} />);
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("iframe")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
    expect(screen.getByText(/<script>window\.pwned=1<\/script>/)).toBeVisible();
  });
});
