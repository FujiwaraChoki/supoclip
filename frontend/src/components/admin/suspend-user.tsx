"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

/** Suspends an account after a confirmation, or lifts the suspension. */
export function SuspendUser({ userId, email, suspended }: { userId: string; email: string; suspended: boolean }) {
  const t = useTranslations("admin");
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [notify, setNotify] = useState(true);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (body: { suspended: boolean; reason?: string; notify?: boolean }) => {
    setError(null);
    setPending(true);
    try {
      const response = await fetch(`/api/admin/users/${userId}/suspension`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || t("suspend.failed"));
      setOpen(false);
      setReason("");
      // The account is suspended either way; say so if only the email failed.
      if (data.emailed === false) setError(t("suspend.emailFailed"));
      router.refresh();
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : t("suspend.failed"));
    } finally {
      setPending(false);
    }
  };

  const message = error && <span role="alert" className="text-xs text-red-600">{error}</span>;

  if (suspended) {
    return (
      <div className="flex flex-col items-end gap-1">
        <Button variant="outline" size="sm" onClick={() => submit({ suspended: false })} disabled={pending}>
          {pending ? t("savingDots") : t("suspend.lift")}
        </Button>
        {message}
      </div>
    );
  }

  return (
    <div className="flex flex-col items-end gap-1">
      <Dialog open={open} onOpenChange={(next) => { setOpen(next); if (next) setError(null); }}>
        <DialogTrigger asChild>
          <Button variant="outline" size="sm">{t("suspend.action")}</Button>
        </DialogTrigger>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("suspend.title", { email })}</DialogTitle>
            <DialogDescription>{t("suspend.body")}</DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <Label htmlFor={`suspend-reason-${userId}`}>{t("suspend.reason")}</Label>
            <Input id={`suspend-reason-${userId}`} value={reason} maxLength={500} onChange={(event) => setReason(event.target.value)} />
          </div>
          <Label className="flex items-center gap-2 font-normal">
            <Checkbox checked={notify} onCheckedChange={(checked) => setNotify(checked === true)} />
            {t("suspend.notify")}
          </Label>
          {open && message}
          <DialogFooter>
            <Button variant="ghost" onClick={() => setOpen(false)} disabled={pending}>{t("cancel")}</Button>
            <Button variant="destructive" onClick={() => submit({ suspended: true, reason, notify })} disabled={pending}>
              {pending ? t("savingDots") : t("suspend.confirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      {!open && message}
    </div>
  );
}
