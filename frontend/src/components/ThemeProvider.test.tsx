import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import ThemeProvider, { ThemeSwitcher } from "./ThemeProvider";

afterEach(() => {
  cleanup();
  localStorage.clear();
  delete document.documentElement.dataset.theme;
});

describe("ThemeSwitcher", () => {
  it("applies and persists the selected theme", () => {
    document.documentElement.dataset.theme = "obsidian-emerald";
    render(
      <ThemeProvider>
        <ThemeSwitcher />
      </ThemeProvider>,
    );

    fireEvent.click(screen.getByText("Theme"));
    fireEvent.click(screen.getByRole("button", { name: /Daylight Studio/ }));

    expect(document.documentElement.dataset.theme).toBe("daylight-studio");
    expect(localStorage.getItem("sizas-theme")).toBe("daylight-studio");
    expect(screen.getByText("Theme").closest("details")).not.toHaveAttribute("open");
  });

  it("uses the current root theme when showing the selected option", async () => {
    document.documentElement.dataset.theme = "midnight-slate";
    render(
      <ThemeProvider>
        <ThemeSwitcher />
      </ThemeProvider>,
    );

    fireEvent.click(screen.getByText("Theme"));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Midnight Slate/ })).toHaveAttribute(
        "aria-pressed",
        "true",
      );
    });
    expect(screen.getByRole("button", { name: /Midnight Slate/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("button", { name: /Obsidian Emerald/ })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
  });
});
