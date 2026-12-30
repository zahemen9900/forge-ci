import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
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

  it("never executes or injects raw HTML or javascript links", () => {
    const hostile =
      'Hello <script>window.pwned=1</script> <em>raw</em> and [click](javascript:alert(1))';
    const { container } = render(<Markdown text={hostile} />);
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("em")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
    expect(screen.getByText(/<script>window\.pwned=1<\/script>/)).toBeVisible();
  });
});
