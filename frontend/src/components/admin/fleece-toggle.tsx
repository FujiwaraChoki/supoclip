"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/button";

interface FleeceToggleProps {
  userId: string;
  enabled: boolean;
}

/** Gives an account Fleece, or takes it away. It sees the tour on its next visit. */
export function FleeceToggle({ userId, enabled }: FleeceToggleProps) {
  const t = useTranslations("admin");
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const router = useRouter();

  const handleToggle = async () => {
    setError(null);
    setIsLoading(true);
    try {
      const response = await fetch(`/api/admin/users/${userId}/fleece`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ fleece: !enabled }),
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.error || t("users.fleeceUpdateFailed"));
      }
      router.refresh();
    } catch (toggleError) {
      setError(toggleError instanceof Error ? toggleError.message : t("users.fleeceUpdateFailed"));
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="flex items-center justify-end gap-2">
      <Button variant="outline" size="sm" onClick={handleToggle} disabled={isLoading}>
        {isLoading ? t("savingDots") : enabled ? t("users.removeFleece") : t("users.giveFleece")}
      </Button>
      {error && <span className="text-xs text-red-600">{error}</span>}
    </div>
  );
}
