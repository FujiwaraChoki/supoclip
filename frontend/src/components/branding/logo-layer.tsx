"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { logoBox, LOGO_SIZE, logoUrl, type LogoPlacement } from "@/lib/brand-logo";
import { TEXT_CORNERS, type TextCorner } from "@/lib/editor/text-transform";
import { cn } from "@/lib/utils";

type Point = { x: number; y: number };
const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));
const NUDGE: Record<string, Point> = { ArrowLeft: { x: -1, y: 0 }, ArrowRight: { x: 1, y: 0 }, ArrowUp: { x: 0, y: -1 }, ArrowDown: { x: 0, y: 1 } };

/**
 * The logo over a preview, at the exact place the render puts it. Fill a positioned parent that has the frame's
 * aspect ratio. Drag it to move, drag a corner to resize; arrow keys do both.
 */
export function LogoLayer({ logo, frame, taskId, disabled = false, onBegin, onChange, onMissing }: {
  logo: LogoPlacement;
  /** The clip's size in pixels. */
  frame: { width: number; height: number };
  taskId?: string;
  disabled?: boolean;
  onBegin?: () => void;
  /** `gesture` is the same for one drag, so it undoes in one step. */
  onChange: (logo: LogoPlacement, gesture: string) => void;
  onMissing?: () => void;
}) {
  const t = useTranslations("home");
  const layer = useRef<HTMLDivElement>(null);
  const drag = useRef<{ at: Point; logo: LogoPlacement; corner?: TextCorner; gesture: string } | null>(null);
  const [picture, setPicture] = useState<{ id: string; width: number; height: number } | null>(null);
  const natural = picture?.id === logo.id ? picture : null;
  const box = natural ? logoBox(natural, logo, frame) : null;

  const change = (start: { logo: LogoPlacement; corner?: TextCorner; gesture: string }, dx: number, dy: number) => {
    if (!natural) return;
    const from = logoBox(natural, start.logo, frame);
    if (start.corner) {
      const outward = ((start.corner.endsWith("e") ? dx : -dx) / from.width + (start.corner.startsWith("s") ? dy : -dy) / from.height) / 2;
      onChange({ ...start.logo, size: clamp(start.logo.size * (1 + outward), LOGO_SIZE.min, LOGO_SIZE.max) }, start.gesture);
      return;
    }
    const share = (value: number, delta: number, room: number) => (room > 0 ? clamp(value + delta / room, 0, 1) : value);
    onChange({
      ...start.logo,
      x: share(start.logo.x, dx, frame.width - from.width),
      y: share(start.logo.y, dy, frame.height - from.height),
    }, start.gesture);
  };
  const handlers = (corner?: TextCorner) => disabled ? {} : {
    onPointerDown: (event: React.PointerEvent<HTMLButtonElement>) => {
      if (event.button !== 0) return;
      event.stopPropagation();
      onBegin?.();
      drag.current = { at: { x: event.clientX, y: event.clientY }, logo, corner, gesture: `logo:${event.timeStamp}` };
      event.currentTarget.setPointerCapture(event.pointerId);
    },
    onPointerMove: (event: React.PointerEvent<HTMLButtonElement>) => {
      const start = drag.current, rect = layer.current?.getBoundingClientRect();
      if (!start || !rect?.width || !(event.buttons & 1)) return;
      const scale = frame.width / rect.width;
      change(start, (event.clientX - start.at.x) * scale, (event.clientY - start.at.y) * scale);
    },
    onPointerUp: () => { drag.current = null; },
    onPointerCancel: () => { drag.current = null; },
    onKeyDown: (event: React.KeyboardEvent<HTMLButtonElement>) => {
      const step = NUDGE[event.key];
      if (!step) return;
      event.preventDefault();
      event.stopPropagation();
      onBegin?.();
      const pixels = (event.shiftKey ? 0.05 : 0.01) * frame.width;
      const grow = step.x - step.y;
      const [dx, dy] = corner
        ? [(corner.endsWith("e") ? grow : -grow) * pixels, (corner.startsWith("s") ? grow : -grow) * pixels]
        : [step.x * pixels, step.y * pixels];
      change({ logo, corner, gesture: "logo:nudge" }, dx, dy);
    },
  };

  return (
    <div ref={layer} className="pointer-events-none absolute inset-0 overflow-hidden">
      <div
        role="group"
        aria-label={t("logo.title")}
        className="group absolute"
        style={box
          ? { left: `${box.x / frame.width * 100}%`, top: `${box.y / frame.height * 100}%`, width: `${box.width / frame.width * 100}%`, height: `${box.height / frame.height * 100}%` }
          : { visibility: "hidden" }}
      >
        {/* eslint-disable-next-line @next/next/no-img-element -- a private image, and its natural size is needed */}
        <img
          key={logo.id}
          src={logoUrl(logo.id, taskId)}
          alt=""
          draggable={false}
          className="size-full select-none"
          style={{ opacity: logo.opacity }}
          onLoad={(event) => setPicture({ id: logo.id, width: event.currentTarget.naturalWidth, height: event.currentTarget.naturalHeight })}
          onError={onMissing}
        />
        {!disabled && <>
          <button
            type="button"
            aria-label={t("logo.move")}
            className="pointer-events-auto absolute inset-0 cursor-move touch-none rounded-[2px] outline-none ring-sky-400 hover:ring-1 focus-visible:ring-2"
            {...handlers()}
          />
          {TEXT_CORNERS.map((corner) => (
            <button
              key={corner}
              type="button"
              tabIndex={corner === "se" ? 0 : -1}
              aria-label={t("logo.resize")}
              className={cn(
                "pointer-events-auto absolute z-10 size-2.5 -translate-x-1/2 -translate-y-1/2 touch-none rounded-[2px] border border-white bg-sky-500 opacity-0 shadow-sm outline-none focus:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100",
                corner === "nw" || corner === "se" ? "cursor-nwse-resize" : "cursor-nesw-resize",
              )}
              style={{ left: corner.endsWith("e") ? "100%" : 0, top: corner.startsWith("s") ? "100%" : 0 }}
              {...handlers(corner)}
            />
          ))}
        </>}
      </div>
    </div>
  );
}
