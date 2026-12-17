"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { parseStudioSettings, type StudioChange, type StudioSettings } from "@/lib/studio-settings";

const endpoint = "/api/preferences/studio";

export function useStudioSettings(initial?: StudioSettings, changed?: (settings: StudioSettings) => void) {
  const t = useTranslations("home.studio");
  const [settings, setSettings] = useState<StudioSettings | undefined>(initial);
  const [failed, setFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  const pending = useRef(false);
  const reload = useCallback(async (signal?: AbortSignal) => {
    setFailed(false);
    try {
      const response = await fetch(endpoint, { cache: "no-store", signal });
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (!signal?.aborted) {
        const updated = parseStudioSettings(data);
        setSettings(updated);
        changed?.(updated);
      }
    } catch {
      if (!signal?.aborted) setFailed(true);
    }
  }, [changed]);

  useEffect(() => {
    if (initial) return;
    const controller = new AbortController();
    void reload(controller.signal);
    return () => controller.abort();
  }, [initial, reload]);

  async function save(change: StudioChange) {
    if (!settings || pending.current || failed) return false;
    pending.current = true;
    setSaving(true);
    try {
      const response = await fetch(endpoint, {
        method: "PATCH",
        body: JSON.stringify({ revision: settings.revision, change }),
        headers: { "Content-Type": "application/json" },
      });
      if (response.status === 409) {
        await reload();
        toast.error(t("conflict"));
        return false;
      }
      if (!response.ok) throw new Error();
      const updated = parseStudioSettings(await response.json());
      setSettings(updated);
      changed?.(updated);
      return true;
    } catch {
      toast.error(t("saveFailed"));
      return false;
    } finally {
      setSaving(false);
      pending.current = false;
    }
  }
  return { settings, save, reload, saving, failed };
}
