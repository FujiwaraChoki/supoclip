import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { server } from "@/test/setup";
import { getPublicBillingPlans } from "@/lib/billing-plans";
import { pickCancellationOffer, type CancellationOffer } from "@/lib/cancellation-feedback";
import { CancelSubscriptionDialog } from "./cancel-subscription-dialog";

vi.mock("@/lib/datafast", () => ({ track: vi.fn() }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const [pro, creator] = getPublicBillingPlans();
const annualOffer = pickCancellationOffer({ eligible: true, currentPlan: pro, nextPlan: creator, interval: "month", usagePct: 10 });

function Harness({
  offer = null,
  onReviewOffer = vi.fn(),
  onCancelled = vi.fn(),
  accessUntil = "2030-03-15T12:00:00Z",
}: {
  offer?: CancellationOffer | null;
  onReviewOffer?: () => void;
  onCancelled?: () => void;
  accessUntil?: string | null;
}) {
  const [open, setOpen] = useState(true);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>Open</button>
      <CancelSubscriptionDialog
        open={open}
        onOpenChange={setOpen}
        plan="pro"
        accessUntil={accessUntil}
        billingInterval="month"
        offer={offer}
        onReviewOffer={onReviewOffer}
        busy={false}
        onCancelled={onCancelled}
      />
    </>
  );
}

describe("CancelSubscriptionDialog", () => {
  it("requires a written reason before moving on", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    expect(screen.getByText("Step 1 of 2")).toBeInTheDocument();
    const reason = screen.getByRole("textbox", { name: /Why are you cancelling/ });
    await user.type(reason, "   ");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Write a short reason to continue.");
    expect(reason).toHaveAttribute("aria-invalid", "true");
    expect(reason).toHaveFocus();
    expect(screen.getByText("Step 1 of 2")).toBeInTheDocument();
  });

  it("skips the offer step when there is none and shows the paid access date", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.type(screen.getByRole("textbox"), "Finished my project");
    await user.keyboard("{Control>}{Enter}{/Control}");
    expect(screen.getByText("Step 2 of 2")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("heading", { name: "Confirm cancellation" })).toHaveFocus());
    expect(screen.getByText(/You keep Pro until March 15, 2030/)).toBeInTheDocument();
    expect(screen.getByText("Finished my project")).toBeInTheDocument();
  });

  it("keeps the draft across Back, the offer and a failed request, then cancels once", async () => {
    const user = userEvent.setup();
    const onReviewOffer = vi.fn();
    const onCancelled = vi.fn();
    const reasons: string[] = [];
    server.use(
      http.post("*/api/billing/cancel", async ({ request }) => {
        reasons.push(((await request.json()) as { reason: string }).reason);
        return reasons.length === 1 ? HttpResponse.json({}, { status: 503 }) : HttpResponse.json({ ok: true });
      }),
    );
    render(<Harness offer={annualOffer} onReviewOffer={onReviewOffer} onCancelled={onCancelled} />);
    await user.type(screen.getByRole("textbox"), "  Too expensive  ");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(screen.getByText("Step 2 of 3")).toBeInTheDocument();
    expect(screen.getByText("Save $19.98 a year on Pro")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Review in Stripe" }));
    expect(onReviewOffer).toHaveBeenCalledWith("pro", "year");
    expect(reasons).toEqual([]);

    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByRole("textbox")).toHaveValue("  Too expensive  ");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await user.click(screen.getByRole("button", { name: "Continue to cancel" }));
    expect(screen.getByText("Step 3 of 3")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Cancel subscription" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Your feedback is still here");
    expect(onCancelled).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(onCancelled).toHaveBeenCalledTimes(1));
    expect(reasons).toEqual(["Too expensive", "Too expensive"]);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("keeps the draft when the dialog is closed and reopened", async () => {
    const user = userEvent.setup();
    render(<Harness accessUntil={null} />);
    await user.type(screen.getByRole("textbox"), "Switching tools");
    await user.click(screen.getByRole("button", { name: "Keep subscription" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: "Open" }));
    expect(screen.getByRole("textbox")).toHaveValue("Switching tools");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(screen.getByText(/Your Pro subscription will stop when the current period ends/)).toBeInTheDocument();
  });
});
