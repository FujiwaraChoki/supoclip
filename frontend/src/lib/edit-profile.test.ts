import { expect, it } from "vitest";
import { parseEditProfile } from "./edit-profile";

it("only imports numerical editing preferences", () => {
  const raw = JSON.stringify({ version: 1, votes: ["Tie"], preferences: {
    irl: { context: .4, extra: true }, dialogue: { question: -.7 }, unknown: { pace: 1 },
  } });
  expect(parseEditProfile(raw).preferences).toEqual({ irl: { context: .4 }, dialogue: { question: -.7 } });
});

it("rejects empty, malformed or out-of-range profiles", () => {
  for (const raw of ["{}", "{\"version\":1}", " ".repeat(4097), "invalid",
    JSON.stringify({ version: 1, preferences: { irl: { pace: 2 } } }),
    JSON.stringify({ version: 1, preferences: { action: { question: "yes" } } }),
  ]) expect(() => parseEditProfile(raw)).toThrow();
});
