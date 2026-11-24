import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import ContactFeedback from "./ContactFeedback";

afterEach(cleanup);

describe("Contact & Feedback", () => {
  it("opens accessibly, closes on Escape, and restores focus", async () => {
    render(<ContactFeedback />);
    const trigger = screen.getByRole("button", { name: "Contact & Feedback" });

    fireEvent.click(trigger);
    expect(await screen.findByRole("dialog", { name: "Contact & Feedback" })).toBeInTheDocument();
    const closeButton = screen.getByRole("button", { name: "Close Contact & Feedback" });
    const submitButton = screen.getByRole("button", { name: "Submit message" });
    expect(closeButton).toHaveFocus();

    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(submitButton).toHaveFocus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(closeButton).toHaveFocus();

    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(trigger).toHaveFocus();
  });

  it("closes when the backdrop is pressed", async () => {
    render(<ContactFeedback />);
    fireEvent.click(screen.getByRole("button", { name: "Contact & Feedback" }));

    const backdrop = await screen.findByTestId("contact-feedback-backdrop");
    fireEvent.mouseDown(backdrop);

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("validates fields and prepares an email draft to the configured recipient", async () => {
    render(<ContactFeedback />);
    fireEvent.click(screen.getByRole("button", { name: "Contact & Feedback" }));

    fireEvent.click(await screen.findByRole("button", { name: "Submit message" }));
    expect(screen.getByText("Add a subject with at least 3 characters.")).toBeInTheDocument();
    expect(screen.getByText("Add a message with at least 10 characters.")).toBeInTheDocument();

    fireEvent.change(screen.getByRole("textbox", { name: /^Subject/ }), {
      target: { value: "A useful note" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: /^Message/ }), {
      target: { value: "The workspace flow feels clear and focused." },
    });
    fireEvent.change(screen.getByRole("textbox", { name: /^Email/ }), {
      target: { value: "not-an-email" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Submit message" }));
    expect(screen.getByText("Enter a valid email address.")).toBeInTheDocument();

    fireEvent.change(screen.getByRole("textbox", { name: /^Email/ }), {
      target: { value: "hello@example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Submit message" }));

    expect(screen.getByRole("button", { name: "Preparing…" })).toBeDisabled();
    expect(await screen.findByRole("heading", { name: "Email draft ready" })).toBeInTheDocument();
    expect(
      screen.getByText(/Open it in your email app, review it, and send it there/),
    ).toBeInTheDocument();
    const emailLink = screen.getByRole("link", { name: "Open email app" });
    const href = emailLink.getAttribute("href");
    expect(href).toMatch(/^mailto:shehroz\.hassan\.ai@gmail\.com\?/);
    const params = new URLSearchParams(href?.split("?")[1]);
    expect(params.get("subject")).toBe("SIZAS Feedback: A useful note");
    expect(params.get("body")).toContain("Reply email: hello@example.com");
    expect(params.get("body")).toContain("The workspace flow feels clear and focused.");
  });
});
