"use client";

import { useCallback, useRef } from "react";

import { ApiRequestError } from "@/lib/api-error";
import { updateStyle, type LearnedStyle, type LearningRun } from "@/lib/style-learning";

/** The run isn't where this page thinks it is: saved, started or discarded in another tab. */
export const movedOn = (error: unknown) => error instanceof ApiRequestError && (error.code === "RUN_MOVED_ON" || error.code === "NOT_FOUND");

export type StyleChanges = Partial<Pick<LearnedStyle, "name" | "settings" | "logo" | "kept">>;

/**
 * Changes to a run's styles: shown at once, stored right after, and put back when that fails. Only the fields of the
 * change that failed go back, and only if nothing newer took their place.
 */
export function useStyleEdits(run: LearningRun, onChange: (change: (run: LearningRun) => LearningRun) => void, onFailed: (error: unknown) => void) {
  /** Each style as the server has it. */
  const stored = useRef(new Map<string, LearnedStyle>());
  /** Which change was the last one to a field. */
  const latest = useRef(new Map<string, number>());
  const counter = useRef(0);
  /** The changes on their way, one after another for each style: the last one said is the last one stored. */
  const pending = useRef(new Map<string, Promise<boolean>>());

  const edit = useCallback((id: string, changes: StyleChanges): Promise<boolean> => {
    const style = run.styles.find((item) => item.id === id);
    if (!style) return Promise.resolve(false);
    if (!stored.current.has(id)) stored.current.set(id, style);
    const fields = Object.keys(changes) as (keyof StyleChanges)[];
    const turn = ++counter.current;
    for (const field of fields) latest.current.set(`${id}.${field}`, turn);
    const show = (values: StyleChanges) => onChange((current) => ({
      ...current, styles: current.styles.map((item) => (item.id === id ? { ...item, ...values } : item)),
    }));
    /** What the server has, for the fields nothing newer has changed. */
    const settle = () => {
      const style = stored.current.get(id)!;
      show(Object.fromEntries(fields.filter((field) => latest.current.get(`${id}.${field}`) === turn).map((field) => [field, style[field]])));
    };
    show(changes);
    const work = (pending.current.get(id) ?? Promise.resolve(true)).then(async () => {
      try {
        stored.current.set(id, (await updateStyle(run.id, id, changes)).style);
        settle();
        return true;
      } catch (error) {
        settle();
        onFailed(error);
        return false;
      }
    });
    pending.current.set(id, work);
    void work.finally(() => { if (pending.current.get(id) === work) pending.current.delete(id); });
    return work;
  }, [run, onChange, onFailed]);

  /** Whether everything said so far is stored. */
  const settled = useCallback(async () => (await Promise.all(pending.current.values())).every(Boolean), []);
  return { edit, settled };
}
