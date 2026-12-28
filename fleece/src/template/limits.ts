/** Ceilings that keep one template, or one scene, from slowing down or crashing a render. */
export const LIMITS = {
  sourceBytes: 64 * 1024,
  elements: 400,
  depth: 40,
  /** After every `each` has been repeated. */
  expandedElements: 1500,
  expandedCharacters: 500_000,
  listEntries: 40,
  /** Characters in one text prop; also the default when a prop sets no `max`. */
  text: 400,
  defaultText: 200,
  defaultList: 12,
} as const;
