import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { ClipperPlanCalculator } from "./clipper-plan-calculator";

it("counts input minutes and generated drafts independently and respects the per-video cap", () => {
  render(<ClipperPlanCalculator pro={{ priceMonthly: "9.99", minuteLimit: 600, youtubeMaxMinutes: 120 }} />);
  expect(screen.getByText("30 credits over the monthly allowance")).toBeVisible();
  expect(screen.getByText("48 of 100 drafts")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Minutes per video"), { target: { value: "130" } });
  expect(screen.getByText("Over the 120-minute limit per video")).toBeVisible();
  expect(screen.getByText("48 of 100 drafts")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Drafts per video"), { target: { value: "26" } });
  expect(screen.getByText("4 drafts over the monthly allowance")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Videos per month"), { target: { value: "" } });
  expect(screen.getByText(/Enter whole numbers/)).toBeVisible();
});
