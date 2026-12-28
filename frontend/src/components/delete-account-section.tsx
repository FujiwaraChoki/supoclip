"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { useRouter } from "next/navigation";
import { AlertIcon, LoadingIcon } from "@/components/icons";
import { authClient } from "@/lib/auth-client";
import { track } from "@/lib/datafast";
import { resetAnalytics } from "@/lib/posthog";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { PageSection } from "@/components/app/page";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

interface DeleteAccountSectionProps {
  email: string;
  // An App Store subscription keeps billing until it's cancelled in the App Store.
  hasAppStoreSubscription?: boolean;
}

export function DeleteAccountSection({ email, hasAppStoreSubscription = false }: DeleteAccountSectionProps) {
  const t = useTranslations("settings");
  const common = useTranslations("common");
  const [open, setOpen] = useState(false);
  const [confirmation, setConfirmation] = useState("");
  const [password, setPassword] = useState("");
  const [isDeleting, setIsDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const router = useRouter();

  const confirmed = confirmation.trim().toLowerCase() === email.trim().toLowerCase();

  const handleOpenChange = (next: boolean) => {
    if (isDeleting) return;
    setOpen(next);
    if (!next) {
      setConfirmation("");
      setPassword("");
      setError(null);
    }
  };

  const handleDelete = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!confirmed || !password || isDeleting) return;

    setIsDeleting(true);
    setError(null);

    try {
      const response = await authClient.deleteUser({ password });
      if (response.error) {
        setError(response.error.message || t("deleteAccount.failed"));
        setIsDeleting(false);
        return;
      }
    } catch (deleteError) {
      setError(deleteError instanceof Error ? deleteError.message : t("deleteAccount.failed"));
      setIsDeleting(false);
      return;
    }

    track("account_deleted");
    // The server already revoked every session; this clears any client state.
    await authClient.signOut().catch(() => undefined);
    resetAnalytics();
    router.push("/");
    router.refresh();
  };

  return (
    <PageSection title={t("deleteAccount.label")} description={t("deleteAccount.hint")} action={
        <Dialog open={open} onOpenChange={handleOpenChange}>
          <DialogTrigger asChild>
            <Button type="button" variant="outline" className="text-destructive hover:bg-destructive/10 hover:text-destructive">{t("deleteAccount.action")}</Button>
          </DialogTrigger>
          <DialogContent>
            <form onSubmit={handleDelete} className="space-y-4">
              <DialogHeader>
                <DialogTitle>{t("deleteAccount.dialogTitle")}</DialogTitle>
                <DialogDescription>{t("deleteAccount.dialogBody")}</DialogDescription>
              </DialogHeader>

              {hasAppStoreSubscription && (
                <Alert className="border-amber-200 bg-amber-50 dark:border-amber-900/60 dark:bg-amber-950/40">
                  <AlertIcon className="h-4 w-4 text-amber-600" />
                  <AlertDescription className="text-sm text-amber-800 dark:text-amber-200">
                    {t("deleteAccount.appStore")}
                  </AlertDescription>
                </Alert>
              )}

              <div className="space-y-2">
                <Label htmlFor="delete-account-confirmation" className="text-sm font-normal">
                  {t.rich("deleteAccount.confirm", {
                    email,
                    strong: (chunks) => <span className="font-semibold">{chunks}</span>,
                  })}
                </Label>
                <Input
                  id="delete-account-confirmation"
                  value={confirmation}
                  onChange={(e) => setConfirmation(e.target.value)}
                  autoComplete="off"
                  disabled={isDeleting}
                />
              </div>

              <div className="space-y-2">
                <Label htmlFor="delete-account-password" className="text-sm font-normal">{t("deleteAccount.password")}</Label>
                <Input
                  id="delete-account-password"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete="current-password"
                  disabled={isDeleting}
                />
              </div>

              {error && (
                <Alert className="border-red-200 bg-red-50 dark:border-red-900/60 dark:bg-red-950/40">
                  <AlertIcon className="h-4 w-4 text-red-500" />
                  <AlertDescription className="text-sm text-red-700 dark:text-red-300">{error}</AlertDescription>
                </Alert>
              )}

              <DialogFooter>
                <Button type="button" variant="outline" onClick={() => handleOpenChange(false)} disabled={isDeleting}>
                  {common("cancel")}
                </Button>
                <Button type="submit" variant="destructive" disabled={!confirmed || !password || isDeleting}>
                  {isDeleting ? <><LoadingIcon className="size-4 animate-spin" />{t("deleteAccount.deleting")}</> : t("deleteAccount.action")}
                </Button>
              </DialogFooter>
            </form>
          </DialogContent>
        </Dialog>
    } />
  );
}
