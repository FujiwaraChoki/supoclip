"use client";

import { useMemo, useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { SaveIcon, TrashIcon } from "@/components/icons";

import { Badge } from "@/components/ui/badge";

export type RuntimeSetting = {
  key: string;
  label: string;
  description: string;
  input_type: "password" | "text";
  source: "environment" | "admin" | "unset";
  configured: boolean;
  has_admin_value: boolean;
  has_env_value: boolean;
  prefer_admin_value: boolean;
  overridden_by_env: boolean;
  updated_at?: string | null;
};

type RuntimeSettingsFormProps = {
  settings: RuntimeSetting[];
};

function sourceBadge(setting: RuntimeSetting, t: (key: string) => string) {
  if (setting.source === "environment") {
    return <Badge className="bg-foreground text-background">{t("runtime.environment")}</Badge>;
  }
  if (setting.source === "admin") {
    return <Badge className="bg-brand-soft text-brand">{t("runtime.adminSetting")}</Badge>;
  }
  return <Badge variant="outline">{t("runtime.unset")}</Badge>;
}

export function RuntimeSettingsForm({ settings }: RuntimeSettingsFormProps) {
  const t = useTranslations("admin");
  const router = useRouter();
  const [values, setValues] = useState<Record<string, string>>({});
  const [deleteKeys, setDeleteKeys] = useState<Record<string, boolean>>({});
  const [priorityOverrides, setPriorityOverrides] = useState<Record<string, boolean>>(
    {},
  );
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [isPending, startTransition] = useTransition();

  const hasChanges = useMemo(
    () =>
      Object.values(values).some((value) => value.trim()) ||
      Object.values(deleteKeys).some(Boolean) ||
      settings.some(
        (setting) =>
          priorityOverrides[setting.key] !== undefined &&
          priorityOverrides[setting.key] !== setting.prefer_admin_value,
      ),
    [deleteKeys, priorityOverrides, settings, values],
  );

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setMessage(null);
    setIsSaving(true);

    try {
      const updates = Object.fromEntries(
        Object.entries(values)
          .map(([key, value]) => [key, value.trim()] as const)
          .filter(([, value]) => Boolean(value)),
      );
      const keysToDelete = Object.entries(deleteKeys)
        .filter(([, shouldDelete]) => shouldDelete)
        .map(([key]) => key);
      const preferAdminValues = Object.fromEntries(
        settings
          .filter(
            (setting) =>
              priorityOverrides[setting.key] !== undefined &&
              priorityOverrides[setting.key] !== setting.prefer_admin_value,
          )
          .map((setting) => [setting.key, priorityOverrides[setting.key]]),
      );

      const response = await fetch("/api/admin/runtime-settings", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          updates,
          delete_keys: keysToDelete,
          prefer_admin_values: preferAdminValues,
        }),
      });

      if (!response.ok) {
        const payload = (await response.json().catch(() => null)) as {
          detail?: string;
          error?: string;
        } | null;
        setError(payload?.detail || payload?.error || t("runtime.saveFailed"));
        return;
      }

      setValues({});
      setDeleteKeys({});
      setPriorityOverrides({});
      setMessage(t("runtime.saved"));
      startTransition(() => router.refresh());
    } finally {
      setIsSaving(false);
    }
  }

  return (
    <form onSubmit={handleSubmit}>
      <div className="divide-y">
        {settings.map((setting) => (
          <div
            key={setting.key}
            className="grid gap-3 px-4 py-4 lg:grid-cols-[220px_1fr_160px_140px] lg:items-start"
          >
            <div>
              <div className="flex items-center gap-2">
                <p className="text-sm font-medium">{setting.label}</p>
                {sourceBadge(setting, t)}
              </div>
              <p className="mt-1 text-xs font-mono text-muted-foreground">{setting.key}</p>
            </div>

            <div>
              <input
                type={setting.input_type}
                value={values[setting.key] ?? ""}
                onChange={(event) =>
                  setValues((current) => ({
                    ...current,
                    [setting.key]: event.target.value,
                  }))
                }
                placeholder={
                  setting.configured ? t("runtime.hiddenValue") : t("runtime.addValue")
                }
                className="h-9 w-full rounded-lg border bg-background px-3 text-sm outline-none transition-shadow placeholder:text-muted-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50"
                autoComplete="off"
              />
              <p className="mt-1 text-xs text-muted-foreground">{setting.description}</p>
              {setting.overridden_by_env && (
                <p className="mt-1 text-xs text-amber-700 dark:text-amber-400">
                  {t("runtime.envOverride")}
                </p>
              )}
            </div>

            <label className="flex items-center gap-2 text-sm text-muted-foreground lg:justify-end">
              <input
                type="checkbox"
                checked={
                  priorityOverrides[setting.key] ?? setting.prefer_admin_value
                }
                disabled={!setting.has_admin_value && !values[setting.key]?.trim()}
                onChange={(event) =>
                  setPriorityOverrides((current) => ({
                    ...current,
                    [setting.key]: event.target.checked,
                  }))
                }
                className="h-4 w-4 rounded border-border accent-foreground"
              />
              {t("runtime.preferSaved")}
            </label>

            <label className="flex items-center gap-2 text-sm text-muted-foreground lg:justify-end">
              <input
                type="checkbox"
                checked={Boolean(deleteKeys[setting.key])}
                disabled={!setting.has_admin_value}
                onChange={(event) =>
                  setDeleteKeys((current) => ({
                    ...current,
                    [setting.key]: event.target.checked,
                  }))
                }
                className="h-4 w-4 rounded border-border accent-foreground"
              />
              <TrashIcon className="h-4 w-4" aria-hidden="true" />
              {t("runtime.clearSaved")}
            </label>
          </div>
        ))}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 border-t px-4 py-4">
        <div className="text-sm">
          {error && <p className="text-red-700 dark:text-red-400">{error}</p>}
          {message && <p className="text-green-700 dark:text-green-400">{message}</p>}
        </div>
        <button
          type="submit"
          disabled={!hasChanges || isPending || isSaving}
          className="inline-flex h-9 items-center gap-2 rounded-lg bg-foreground px-4 text-sm font-medium text-background transition-colors hover:bg-foreground/90 disabled:cursor-not-allowed disabled:opacity-50"
        >
          <SaveIcon className="h-4 w-4" aria-hidden="true" />
          {isPending || isSaving ? t("runtime.saving") : t("runtime.save")}
        </button>
      </div>
    </form>
  );
}
