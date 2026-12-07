"use client";
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";

/** Map a caret index from raw input onto formatted text without jumping across collapsed whitespace. */
function mapCaret(raw: string, formatted: string, offset: number): number {
  const before = raw.slice(0, offset);
  const trailingSpace = /\s$/.test(before) && /\S/.test(before);
  const nonSpaceBefore = before.replace(/\s+/g, "").length;
  if (nonSpaceBefore === 0) return 0;
  let seen = 0;
  for (let i = 0; i < formatted.length; i++) {
    if (!/\s/.test(formatted[i])) {
      seen++;
      if (seen === nonSpaceBefore) {
        // Only step past a following space if it's an actual inline space (not a newline),
        // and only when the raw text did not already have whitespace after the caret.
        const nextChar = formatted[i + 1];
        const rawAfter = raw[offset] ?? "";
        if (trailingSpace && nextChar === " " && !/\s/.test(rawAfter)) return i + 2;
        return i + 1;
      }
    }
  }
  return formatted.length;
}

/** Edit a text layer in its own bounds. Enter/blur commits; Escape cancels. */
export function InlineText({ value, label, buttonLabel = value, title, onCommit, onBegin, onEditing, onDraft, formatValue, editorStyle, onMoveStart, onMove, onNudge, className, style, children, multiline = false, maxLength }: {
  value: string;
  label: string;
  buttonLabel?: string;
  title?: string;
  onCommit: (value: string) => void;
  onBegin?: () => void;
  onEditing?: (editing: boolean) => void;
  onDraft?: (text: string | null) => void;
  formatValue?: (text: string) => string;
  editorStyle?: CSSProperties;
  onMoveStart?: () => void;
  onMove?: (dx: number, dy: number) => void;
  onNudge?: (dx: number, dy: number) => void;
  className?: string;
  style?: CSSProperties;
  children?: ReactNode;
  multiline?: boolean;
  maxLength?: number;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(value);
  const finished = useRef(false);
  const editingRef = useRef(false);
  const textRef = useRef(text);
  textRef.current = text;
  const onDraftRef = useRef(onDraft);
  onDraftRef.current = onDraft;
  const onCommitRef = useRef(onCommit);
  onCommitRef.current = onCommit;
  const drag = useRef<{ x: number; y: number; moved: boolean } | null>(null);
  const dragged = useRef(false);
  // If this layer unmounts mid-edit (e.g. clicking the timeline ruler seeks away before blur),
  // commit pending text and always clear any canvas preview draft so it never sticks.
  useEffect(() => () => {
    if (editingRef.current && !finished.current) {
      finished.current = true;
      editingRef.current = false;
      onCommitRef.current(textRef.current.trim().replace(/\s+/g, " "));
      onDraftRef.current?.(null);
    }
  }, []);
  const finish = (commit: boolean) => {
    if (finished.current) return;
    finished.current = true;
    editingRef.current = false;
    if (commit) onCommit(text.trim().replace(/\s+/g, " "));
    onDraft?.(null);
    setEditing(false);
    onEditing?.(false);
  };
  if (!editing) return (
    <button type="button" aria-label={buttonLabel} title={title} className={`${className ?? ""} ${onMove ? "touch-none" : ""}`} style={style}
      onKeyDown={event => {
        if (!onNudge || !["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key)) return;
        event.preventDefault();
        event.stopPropagation();
        const step = event.shiftKey ? 10 : 1;
        onNudge(event.key === "ArrowLeft" ? -step : event.key === "ArrowRight" ? step : 0, event.key === "ArrowUp" ? -step : event.key === "ArrowDown" ? step : 0);
      }}
      onPointerDown={event => {
        if (!onMove || event.button !== 0) return;
        dragged.current = false;
        drag.current = { x: event.clientX, y: event.clientY, moved: false };
        onMoveStart?.();
        event.currentTarget.setPointerCapture(event.pointerId);
      }}
      onPointerMove={event => {
        const from = drag.current;
        if (!from || !(event.buttons & 1)) return;
        const dx = event.clientX - from.x, dy = event.clientY - from.y;
        if (Math.hypot(dx, dy) > 3) from.moved = true;
        if (from.moved) onMove?.(dx, dy);
      }}
      onPointerUp={() => {
        const moved = drag.current?.moved ?? false;
        drag.current = null;
        if (moved) {
          dragged.current = true;
          // Clear after the browser dispatches the pointerup's click event so moving a layer
          // never opens inline editing, while a later keyboard Enter/Space still works.
          setTimeout(() => { dragged.current = false; }, 0);
        }
      }}
      onPointerCancel={() => { drag.current = null; dragged.current = false; }}
      onLostPointerCapture={() => { drag.current = null; }}
      onClick={() => {
      if (dragged.current) { dragged.current = false; return; }
      finished.current = false;
      editingRef.current = true;
      const initial = formatValue?.(value) ?? value;
      setText(initial);
      textRef.current = initial;
      setEditing(true);
      onEditing?.(true);
      onBegin?.();
      onDraft?.(initial);
    }}>{children}</button>
  );
  const props = {
    autoFocus: true,
    "aria-label": label,
    value: text,
    maxLength,
    className,
    style: { ...style, ...editorStyle },
    spellCheck: false,
    onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      const input = event.target, raw = input.value;
      const formatted = (event.nativeEvent as InputEvent).isComposing ? raw : formatValue?.(raw) ?? raw;
      const start = mapCaret(raw, formatted, input.selectionStart ?? raw.length);
      const end = mapCaret(raw, formatted, input.selectionEnd ?? raw.length);
      setText(formatted);
      textRef.current = formatted;
      onDraft?.(formatted);
      if (formatted !== raw) requestAnimationFrame(() => {
        if (document.activeElement === input) input.setSelectionRange(start, end);
      });
    },
    onBlur: () => finish(true),
    onKeyDown: (event: React.KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      event.stopPropagation();
      if (event.nativeEvent.isComposing) return;
      if (event.key === "Escape" || (event.key === "Enter" && !event.shiftKey)) {
        event.preventDefault();
        finish(event.key === "Enter");
      }
    },
  };
  return multiline ? <textarea {...props} /> : <input {...props} />;
}
