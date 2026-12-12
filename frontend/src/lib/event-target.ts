/**
 * `closest()` for an event's target. A key event can target the window, the document or a text node,
 * none of which has `closest`; a text node is matched from its parent element, the others match nothing.
 */
export function closestFromEvent(event: Event, selector: string): Element | null {
  const target = event.target;
  const element = target instanceof Element ? target : target instanceof Node ? target.parentElement : null;
  return element?.closest(selector) ?? null;
}
