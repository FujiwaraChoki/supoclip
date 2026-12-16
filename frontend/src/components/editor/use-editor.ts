"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiRequestError, parseApiError } from "@/lib/api-error";
import { remapCaptionTransforms, type EditDocument, type EditorState, type VideoSave } from "@/lib/editor/document";
import type { EditorJourney } from "@/lib/editor/journey";
import { draftCacheKey, readDraft, removeDraft, writeDraft } from "@/lib/editor/draft-cache";

export async function editorRequest<T>(
  url: string,
  method = "GET",
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(url, {
    method,
    cache: "no-store",
    ...(signal ? { signal } : {}),
    ...(body === undefined
      ? {}
      : {
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }),
  });
  if (!response.ok)
    throw new ApiRequestError(await parseApiError(response, "Could not update the editor."));
  return response.json();
}
interface History {
  past: EditDocument[];
  present: EditDocument;
  future: EditDocument[];
}

/** Deterministic JSON serialization so object key order never triggers false draft diffs or conflict prompts. */
export function stableStringify(value: unknown): string {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map((item) => (item === undefined ? "null" : stableStringify(item))).join(",")}]`;
  const entries = Object.entries(value as Record<string, unknown>)
    .filter(([, v]) => v !== undefined)
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  return `{${entries.map(([k, v]) => `${JSON.stringify(k)}:${stableStringify(v)}`).join(",")}}`;
}

/**
 * Memoized variant of `stableStringify` for immutable `EditDocument` subtrees owned by `useEditor`.
 * Unchanged branches (e.g., `words`, `fx`, `segments`, `broll`) reuse their cached serialization in O(1).
 */
function stableStringifyCached(value: unknown, cache: WeakMap<object, string>): string {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  const hit = cache.get(value);
  if (hit !== undefined) return hit;
  let result: string;
  if (Array.isArray(value)) {
    const parts = new Array<string>(value.length);
    for (let i = 0; i < value.length; i++) {
      const item = value[i];
      parts[i] = item === undefined ? "null" : stableStringifyCached(item, cache);
    }
    result = `[${parts.join(",")}]`;
  } else {
    const record = value as Record<string, unknown>;
    const keys = Object.keys(record).filter((k) => record[k] !== undefined).sort();
    const parts = new Array<string>(keys.length);
    for (let i = 0; i < keys.length; i++) {
      const k = keys[i];
      parts[i] = `${JSON.stringify(k)}:${stableStringifyCached(record[k], cache)}`;
    }
    result = `{${parts.join(",")}}`;
  }
  cache.set(value, result);
  return result;
}

/** Fast structural equality matching `stableStringify` semantics (undefined object properties ignored). */
function jsonEqual(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true;
  if (typeof a === "number" && typeof b === "number") return a === b;
  if (a === null || b === null || typeof a !== "object" || typeof b !== "object") return false;
  const aArr = Array.isArray(a);
  if (aArr !== Array.isArray(b)) return false;
  if (aArr) {
    const x = a as unknown[];
    const y = b as unknown[];
    if (x.length !== y.length) return false;
    for (let i = 0; i < x.length; i++) {
      const xi = x[i] === undefined ? null : x[i];
      const yi = y[i] === undefined ? null : y[i];
      if (!jsonEqual(xi, yi)) return false;
    }
    return true;
  }
  const x = a as Record<string, unknown>;
  const y = b as Record<string, unknown>;
  const xKeys = Object.keys(x);
  let xDefined = 0;
  for (let i = 0; i < xKeys.length; i++) {
    const k = xKeys[i];
    const xv = x[k];
    if (xv === undefined) continue;
    xDefined += 1;
    if (!jsonEqual(xv, y[k])) return false;
  }
  const yKeys = Object.keys(y);
  let yDefined = 0;
  for (let i = 0; i < yKeys.length; i++) {
    if (y[yKeys[i]] !== undefined) yDefined += 1;
  }
  return xDefined === yDefined;
}

function upgradeCachedHistory(history: History, server: EditDocument): History {
  const upgrade = (document: EditDocument): EditDocument => withFx({
    ...server,
    ...document,
    // Missing means this cache predates editable B-roll; [] is an intentional removal.
    broll: structuredClone(document.broll ?? server.broll ?? []),
    ...(document.hookTiming !== undefined || server.hookTiming !== undefined
      ? { hookTiming: structuredClone(document.hookTiming ?? null) } : {}),
    // Missing placement fields mean the original layout, including in old undo
    // snapshots. Inheriting today's server placement would corrupt undo.
    ...(document.textTransforms !== undefined || server.textTransforms !== undefined
      ? { textTransforms: structuredClone(document.textTransforms ?? {}) } : {}),
    ...(document.captionTransforms !== undefined || server.captionTransforms !== undefined
      ? { captionTransforms: Object.fromEntries(Object.entries(document.captionTransforms ?? {}).map(([key, value]) => [key, { ...value, size: value.size ?? null }])) } : {}),
  });
  // Dynamic edits: a cached draft without `fx` predates them, and null means absent (the server reads both alike and
  // seeds the clip's edits), so both take the server's. "Removed" is an inert DocFx, never null. Null is never kept.
  const withFx = (document: EditDocument): EditDocument => {
    const { fx, ...rest } = document;
    const value = fx ?? server.fx;
    return value ? { ...rest, fx: structuredClone(value) } : rest;
  };
  return {
    past: history.past.map(upgrade),
    present: upgrade(history.present),
    future: history.future.map(upgrade),
  };
}
export function useEditor(endpoint: string, journey?: EditorJourney) {
  const [asset, setAsset] = useState<EditorState | null>(null);
  const [history, setHistory] = useState<History | null>(null);
  const [status, setStatus] = useState("Preparing preview…");
  const [error, setError] = useState<string | null>(null);
  const [storageError, setStorageError] = useState(false);
  const [draftRevision, setDraftRevision] = useState(0);
  const [appliedRevision, setAppliedRevision] = useState(0);
  // Undo can produce the saved video at a newer draft revision. A later
  // render invalidates that match even when a PATCH arrives out of order.
  const [matchesRevision, setMatchesRevision] = useState<number | null>(null);
  const [videoSave, setVideoSave] = useState<VideoSave | null>(null);
  const [startingSave, setStartingSave] = useState(false);
  const [videoError, setVideoError] = useState<"failed" | "conflict" | "busy" | null>(null);
  const requesting = useRef(false);
  const syncVideo = useCallback((state: EditorState) => {
    setDraftRevision(state.draft.revision);
    setAppliedRevision(state.appliedRevision ?? 0);
    setMatchesRevision(state.matchesVideo ? state.appliedRevision ?? 0 : null);
    setVideoSave(state.videoSave ?? null);
    setVideoError(!state.matchesVideo && state.videoSave?.status === "failed" && state.videoSave.saveRevision > (state.appliedRevision ?? 0) ? "failed" : null);
  }, []);
  const historyRef = useRef<History | null>(null);
  const assetRef = useRef<EditorState | null>(null);
  const revision = useRef(0),
    saved = useRef(""),
    originalKey = useRef("");
  const conflictRef = useRef(false);
  const rebuildingRef = useRef(false);
  const inFlight = useRef<Promise<void> | null>(null);
  const inFlightDoc = useRef<string | null>(null);
  const mounted = useRef(true);
  const cacheKey = draftCacheKey(endpoint);
  const lastEdit = useRef({ group: "", at: 0 });
  const stableCacheRef = useRef(new WeakMap<object, string>());
  const docJsonCacheRef = useRef(new WeakMap<EditDocument, string>());
  const pendingCacheTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [generation, setGeneration] = useState(0);
  const docKey = useCallback((doc: EditDocument) => stableStringifyCached(doc, stableCacheRef.current), []);
  const clearPendingCache = useCallback(() => {
    if (pendingCacheTimer.current !== null) {
      clearTimeout(pendingCacheTimer.current);
      pendingCacheTimer.current = null;
    }
  }, []);
  // A bounded browser copy: unsaved edits, plus a short undo history across reloads.
  const cache = useCallback(
    (value: History, presentDocKey?: string) => {
      clearPendingCache();
      const basis = assetRef.current?.basis;
      const unsaved = (presentDocKey ?? docKey(value.present)) !== saved.current;
      const stored = !!basis && writeDraft(cacheKey, basis, revision.current, value, unsaved, docJsonCacheRef.current);
      // Failing to keep undo history for a saved draft is not worth a warning.
      if (mounted.current) setStorageError(!stored && unsaved);
    },
    [cacheKey, clearPendingCache, docKey],
  );
  const scheduleCache = useCallback(() => {
    clearPendingCache();
    pendingCacheTimer.current = setTimeout(() => {
      pendingCacheTimer.current = null;
      if (historyRef.current) cache(historyRef.current);
    }, 250);
  }, [cache, clearPendingCache]);
  const flushCache = useCallback(() => {
    if (pendingCacheTimer.current !== null && historyRef.current) {
      cache(historyRef.current);
    }
  }, [cache]);
  const publish = useCallback(
    (next: History, { deferCache = false, fromHistory = true }: { deferCache?: boolean; fromHistory?: boolean } = {}) => {
      if (historyRef.current) journey?.change(historyRef.current.present, next.present, fromHistory);
      historyRef.current = next;
      setHistory(next);
      const nextKey = docKey(next.present);
      if (deferCache) scheduleCache();
      else cache(next, nextKey);
      const isSaved = !conflictRef.current && nextKey === saved.current;
      setStatus(isSaved ? "All changes saved" : "Unsaved changes");
      if (isSaved) setError(null);
    },
    [cache, docKey, scheduleCache, journey],
  );
  const update = useCallback(
    (change: (doc: EditDocument) => EditDocument, group = "") => {
      const current = historyRef.current;
      if (!current) return;
      const changed = change(current.present);
      const next = changed.words !== current.present.words || changed.captions.wordsPerLine !== current.present.captions.wordsPerLine
        ? remapCaptionTransforms(current.present, changed) : changed;
      if (jsonEqual(next, current.present)) return;
      const coalesce = Boolean(
        group &&
        lastEdit.current.group === group &&
        (group.startsWith("gesture:") || Date.now() - lastEdit.current.at < 700),
      );
      publish(
        {
          past: coalesce
            ? current.past
            : [...current.past, current.present].slice(-50),
          present: next,
          future: [],
        },
        { deferCache: coalesce, fromHistory: false },
      );
      lastEdit.current = { group, at: Date.now() };
    },
    [publish],
  );
  const undo = useCallback(() => {
    const h = historyRef.current;
    if (h?.past.length)
      publish({
        past: h.past.slice(0, -1),
        present: h.past[h.past.length - 1],
        future: [h.present, ...h.future],
      });
    lastEdit.current.group = "";
  }, [publish]);
  // A complete snapshot owns its caption placements. Remapping them from
  // today's draft would silently move words in the restored version.
  const restore = useCallback((document: EditDocument) => {
    const h = historyRef.current;
    if (!h || JSON.stringify(h.present) === JSON.stringify(document)) return;
    lastEdit.current.group = "";
    publish({ past: [...h.past, h.present].slice(-50), present: document, future: [] });
  }, [publish]);
  const redo = useCallback(() => {
    const h = historyRef.current;
    if (h?.future.length)
      publish({
        past: [...h.past, h.present],
        present: h.future[0],
        future: h.future.slice(1),
      });
    lastEdit.current.group = "";
  }, [publish]);
  const save = useCallback(async () => {
    flushCache();
    // All callers drain the same serialized queue, including edits made during a save.
    for (;;) {
      while (inFlight.current) {
        const pending = inFlight.current;
        const pendingDoc = inFlightDoc.current;
        const currentKey = historyRef.current ? docKey(historyRef.current.present) : null;
        if (pendingDoc !== null && currentKey !== pendingDoc) {
          // A newer edit superseded the in-flight save; ignore its failure and save the latest draft.
          await pending.catch(() => {});
        } else {
          await pending;
        }
      }
      if (rebuildingRef.current) return;
      const h = historyRef.current,
        a = assetRef.current;
      if (!h || !a) return;
      const key = docKey(h.present);
      if (key === saved.current) return;
      const document = h.present;
      if (mounted.current) setStatus("Saving…");
      const operation = (async () => {
        try {
          const result = await editorRequest<Pick<EditorState, "appliedRevision" | "matchesVideo"> & { revision: number; basis?: string }>(
            endpoint,
            "PATCH",
            { basis: a.basis, revision: revision.current, document },
          );
          revision.current = result.revision;
          saved.current = key;
          conflictRef.current = false;
          if (result.basis && assetRef.current && result.basis !== assetRef.current.basis) {
            assetRef.current = { ...assetRef.current, basis: result.basis };
            if (mounted.current) setAsset(assetRef.current);
          }
          // Persist the updated revision locally even if the user navigated away while the save was in flight.
          if (historyRef.current) cache(historyRef.current);
          if (mounted.current) {
            setDraftRevision(result.revision);
            setMatchesRevision(result.matchesVideo ? result.appliedRevision ?? 0 : null);
            if (result.matchesVideo) setVideoError(null);
            setError(null);
            setStatus(
              historyRef.current && docKey(historyRef.current.present) === saved.current
                ? "All changes saved"
                : "Unsaved changes",
            );
          }
        } catch (e) {
          if (mounted.current) {
            setError(e instanceof Error ? e.message : "Could not save draft");
            setStatus("Save failed · draft kept locally");
          }
          throw e;
        }
      })();
      inFlight.current = operation;
      inFlightDoc.current = key;
      try {
        await operation;
      } finally {
        if (inFlight.current === operation) {
          inFlight.current = null;
          inFlightDoc.current = null;
        }
      }
    }
  }, [cache, docKey, endpoint, flushCache]);
  const activeJob = videoSave?.status === "queued" || videoSave?.status === "rendering" ? videoSave.id : null;
  // Only explicit saves render video. A newly typed change can autosave
  // during a render without being reported as part of that video.
  const saveVideo = useCallback(async () => {
    if (requesting.current || activeJob || !assetRef.current) return;
    requesting.current = true;
    setStartingSave(true);
    setVideoError(null);
    try {
      await save();
      if (!mounted.current || !assetRef.current || revision.current === appliedRevision) return;
      lastEdit.current.group = "";
      const submitted = revision.current;
      const job = await editorRequest<VideoSave>(`${endpoint}/save`, "POST", {
        basis: assetRef.current.basis, revision: revision.current,
      });
      if (!mounted.current) return;
      setVideoSave(job);
      if (job.status === "completed") {
        setAppliedRevision(job.saveRevision);
        if (revision.current === submitted) setMatchesRevision(job.saveRevision);
      }
    } catch (error) {
      if (mounted.current) {
        const code = error instanceof ApiRequestError ? error.code : null;
        setVideoError(code === "EDITOR_DRAFT_CONFLICT" ? "conflict" : code === "EDITOR_RENDER_BUSY" ? "busy" : "failed");
      }
    } finally {
      requesting.current = false;
      if (mounted.current) setStartingSave(false);
    }
  }, [activeJob, appliedRevision, endpoint, save]);
  useEffect(() => {
    if (!activeJob) return;
    const controller = new AbortController();
    const signal = controller.signal;
    let timer: ReturnType<typeof setTimeout>;
    let failures = 0;
    const poll = async () => {
      try {
        const job = await editorRequest<VideoSave>(`${endpoint}/exports/${activeJob}`, "GET", undefined, signal);
        if (signal.aborted) return;
        setVideoSave(job);
        if (job.status === "completed") {
          setAppliedRevision(job.saveRevision);
          if (job.matchingDraftRevision === revision.current) setMatchesRevision(job.saveRevision);
          return;
        }
        if (job.status === "failed" || job.status === "cancelled") {
          setVideoError("failed");
          return;
        }
        failures = 0;
      } catch {
        if (signal.aborted) return;
        if (++failures === 3) {
          setVideoSave(null);
          setVideoError("failed");
          return;
        }
      }
      timer = setTimeout(poll, 1200);
    };
    timer = setTimeout(poll, 500);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [activeJob, endpoint]);
  useEffect(() => {
    mounted.current = true;
    rebuildingRef.current = false;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const state = await editorRequest<EditorState>(endpoint);
        if (stopped) return;
        setAsset(state);
        if (state.status === "unprepared") {
          await editorRequest(`${endpoint}/prepare`, "POST");
          if (!stopped) timer = setTimeout(load, 1500);
          return;
        }
        if (state.status === "preparing") {
          timer = setTimeout(load, 1500);
          return;
        }
        if (state.status === "failed") {
          setError(state.error || "Preview preparation failed");
          return;
        }
        assetRef.current = state;
        syncVideo(state);
        revision.current = state.draft.revision;
        saved.current = docKey(state.draft.document);
        originalKey.current = docKey(state.original);
        let h: History = {
          past: [],
          present: state.draft.document,
          future: [],
        };
        let conflict = false;
        try {
          const local = readDraft(cacheKey);
          if (
            local?.basis === state.basis &&
            local.history.present?.version === 1
          ) {
            const restored = upgradeCachedHistory(local.history, state.draft.document);
            if (local.revision === state.draft.revision) {
              // A confirmed copy may differ in JSON key order or omitted
              // defaults after a database round trip. Reuse its undo history,
              // but only restore local content if it was actually unsynced.
              h = local.unsaved ? restored : { ...restored, present: state.draft.document };
            } else if (docKey(restored.present) === saved.current) {
              h = restored;
            } else if (local.unsaved) {
              h = restored;
              conflict = true;
              revision.current = local.revision;
              setError(
                "A newer draft exists on the server. Your local changes are retained. Download a draft backup, then reload the saved version to resolve the conflict.",
              );
            }
          }
        } catch {
          /* An unreadable local cache never prevents server recovery. */
        }
        conflictRef.current = conflict;
        const presentDocKey = docKey(h.present);
        // Rewrite the copy in the bounded format (older releases kept 50 steps).
        if (!conflict) {
          const unsaved = presentDocKey !== saved.current;
          if (!writeDraft(cacheKey, state.basis, revision.current, h, unsaved, docJsonCacheRef.current) && unsaved) setStorageError(true);
        }
        historyRef.current = h;
        setHistory(h);
        journey?.ready((state.draft.revision !== (state.appliedRevision ?? 0) && !state.matchesVideo) ||
          JSON.stringify(h.present) !== saved.current);
        setStatus(
          !conflict && presentDocKey === saved.current
            ? "All changes saved"
            : "Recovered local draft",
        );
      } catch (e) {
        if (!stopped)
          setError(e instanceof Error ? e.message : "Could not load editor");
      }
    }
    void load();
    return () => {
      stopped = true;
      mounted.current = false;
      clearTimeout(timer);
      flushCache();
    };
  }, [cacheKey, docKey, endpoint, flushCache, generation, journey, syncVideo]);
  useEffect(() => {
    if (!history || error || conflictRef.current || rebuildingRef.current) return;
    const timer = setTimeout(() => void save().catch(() => {}), 700);
    return () => clearTimeout(timer);
  }, [history, save, error]);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      flushCache();
      if (
        historyRef.current &&
        docKey(historyRef.current.present) !== saved.current
      )
        event.preventDefault();
    };
    const onHide = () => {
      if (document.visibilityState === "hidden") flushCache();
    };
    window.addEventListener("beforeunload", warn);
    window.addEventListener("pagehide", flushCache);
    document.addEventListener("visibilitychange", onHide);
    return () => {
      window.removeEventListener("beforeunload", warn);
      window.removeEventListener("pagehide", flushCache);
      document.removeEventListener("visibilitychange", onHide);
    };
  }, [docKey, flushCache]);
  const reload = async () => {
    flushCache();
    if (inFlight.current) await inFlight.current.catch(() => {});
    const state = await editorRequest<EditorState>(endpoint);
    if (state.status !== "ready") throw new Error("Preview is not ready");
    lastEdit.current.group = "";
    conflictRef.current = false;
    revision.current = state.draft.revision;
    saved.current = docKey(state.draft.document);
    originalKey.current = docKey(state.original);
    assetRef.current = state;
    const h = { past: [], present: state.draft.document, future: [] };
    historyRef.current = h;
    cache(h, saved.current);
    if (mounted.current) {
      syncVideo(state);
      setAsset(state);
      setHistory(h);
      setError(null);
      setStatus("All changes saved");
    }
  };
  /**
   * Re-read the session's media facts (face track, matte, analysis state) after a job on the server changed them,
   * e.g. "Analyse face". The draft, its history and its revision are left alone; a session that was rebuilt
   * meanwhile (another basis) is not adopted, so a save never lands on a basis the draft was not made for.
   */
  const refreshAsset = useCallback(async () => {
    const current = assetRef.current;
    if (!current) return false;
    const state = await editorRequest<EditorState>(endpoint);
    if (state.status !== "ready" || state.basis !== current.basis || assetRef.current !== current) return false;
    const next = { ...state, draft: current.draft };
    assetRef.current = next;
    if (mounted.current) setAsset(next);
    return true;
  }, [endpoint]);
  /** Retry unsaved changes after freeing space without recreating a saved copy. */
  const recache = useCallback(() => {
    const current = historyRef.current;
    if (current && docKey(current.present) !== saved.current) cache(current);
  }, [cache, docKey]);
  /**
   * Adopt a new clip filename (basis) after an export is saved back to the clip, keeping the current
   * draft, undo history, and revision intact without forcing a full editor reload.
   */
  const adoptBasis = useCallback(
    (newBasis: string, appliedRevision?: number | null) => {
      const current = assetRef.current;
      if (!current) return;
      const next: EditorState = {
        ...current,
        basis: newBasis,
        appliedRevision:
          typeof appliedRevision === "number" ? appliedRevision : revision.current,
      };
      assetRef.current = next;
      if (mounted.current) {
        setAsset(next);
        setAppliedRevision(next.appliedRevision ?? 0);
        setMatchesRevision(null);
        // Clear any transient basis-mismatch error that raced with the clip filename flip.
        if (!conflictRef.current) setError(null);
      }
      if (historyRef.current) cache(historyRef.current);
    },
    [cache],
  );
  /**
   * Prepare the clip's editing copy again from the original video and start
   * a fresh draft. The server keeps the replaced draft as a backup; the
   * caller explains that before calling this.
   */
  const rebuild = async () => {
    flushCache();
    rebuildingRef.current = true;
    try {
      if (inFlight.current) await inFlight.current.catch(() => {});
      await editorRequest(`${endpoint}/rebuild`, "POST", { revision: revision.current });
      clearPendingCache();
      conflictRef.current = false;
      removeDraft(cacheKey);
      historyRef.current = null;
      assetRef.current = null;
      saved.current = "";
      originalKey.current = "";
      if (mounted.current) {
        setHistory(null);
        setAsset(null);
        setVideoSave(null);
        setVideoError(null);
        setError(null);
        setStorageError(false);
        setStatus("Preparing preview…");
        setGeneration((value) => value + 1);
      }
    } catch (e) {
      rebuildingRef.current = false;
      throw e;
    }
  };
  const presentKey = useMemo(() => (history ? docKey(history.present) : ""), [docKey, history]);
  const isDraftSaved = presentKey !== "" && presentKey === saved.current && !conflictRef.current;
  const hasUnappliedEdits =
    !!asset &&
    !!history &&
    (!isDraftSaved || (appliedRevision > 0
      ? draftRevision !== appliedRevision && matchesRevision !== appliedRevision
      : draftRevision > 0 && presentKey !== originalKey.current));
  return {
    asset,
    document: history?.present ?? null,
    restore,
    update,
    undo,
    redo,
    canUndo: !!history?.past.length,
    canRedo: !!history?.future.length,
    save,
    saveVideo,
    videoError,
    savingVideo: startingSave || !!activeJob,
    renderingVideo: !!activeJob,
    videoProgress: activeJob ? videoSave?.progress ?? 0 : 0,
    videoChanged: hasUnappliedEdits,
    appliedRevision,
    reload,
    refreshAsset,
    recache,
    adoptBasis,
    rebuild,
    status,
    error,
    storageError,
    savedRevision: draftRevision,
    hasUnappliedEdits,
  };
}
