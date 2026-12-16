import { render, screen } from "@testing-library/react";
import { it, expect } from "vitest";
import FeedbackLoading from "./loading";

it("announces loading while the inbox route is pending", () => {
  render(<FeedbackLoading />);
  expect(screen.getByRole("status", { name: "Loading" })).toBeInTheDocument();
});
