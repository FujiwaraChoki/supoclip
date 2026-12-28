"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";
import { MaintenanceManager } from "@/components/admin/maintenance-manager";
import { useSession } from "@/lib/auth-client";

export default function MaintenancePage() {
  const t = useTranslations("admin");
  const { data: session, isPending } = useSession();
  if (isPending) return <main className="p-8 text-sm text-muted-foreground">{t("maintenance.loading")}</main>;
  if (!(session?.user as { is_admin?: boolean } | undefined)?.is_admin) {
    return <main className="p-8"><h1 className="font-display text-2xl font-bold">{t("maintenance.title")}</h1><p className="mt-3 text-sm text-muted-foreground">{t("maintenance.adminOnly")}</p></main>;
  }
  return (
    <main className="mx-auto w-full max-w-3xl space-y-6 px-4 py-8 sm:px-8">
      <div>
        <Link href="/admin" className="text-sm text-muted-foreground hover:underline">{t("maintenance.back")}</Link>
        <h1 className="mt-3 font-display text-3xl font-bold tracking-tight">{t("maintenance.title")}</h1>
      </div>
      <MaintenanceManager />
    </main>
  );
}
