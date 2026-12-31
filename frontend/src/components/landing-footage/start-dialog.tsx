"use client";

import { useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { SignUp } from "@/components/auth/sign-up";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { VIDEO_SOURCE_LABELS } from "@/components/video-source-icon";
import { authPagePath } from "@/lib/auth-redirect";
import { RESUME_RETURN_PATH } from "@/lib/pending-generation";
import { validateVideoSourceUrl } from "@/lib/video-upload";
import { youtubeVideoId } from "@/lib/youtube-url";
import { cn } from "@/lib/utils";
import { DISPLAY } from "./kit";

/** Sign-up on the page itself, with the pasted video in view so it is clear what the account is for. */
export function StartDialog({ open, url, onOpenChange }: { open: boolean; url: string | null; onOpenChange: (open: boolean) => void }) {
  const t = useTranslations("marketing.footage.start");
  const tAuth = useTranslations("auth.signUpPage");
  const next = url ? RESUME_RETURN_PATH : "/";
  // "Check your inbox" replaces the form and brings its own heading.
  const [verifying, setVerifying] = useState(false);
  const change = (value: boolean) => {
    if (!value) setVerifying(false);
    onOpenChange(value);
  };

  return (
    <Dialog open={open} onOpenChange={change}>
      {/* Near the top on phones: centred, the keyboard would cover the form. */}
      <DialogContent className="max-h-[calc(100dvh-1.5rem)] max-w-md grid-cols-1 gap-0 overflow-y-auto rounded-3xl p-6 max-sm:top-3 max-sm:translate-y-0 sm:p-8">
        <DialogTitle className={cn(DISPLAY, "pr-8 text-2xl leading-tight", verifying && "sr-only")}>{t(url ? "titleVideo" : "title")}</DialogTitle>
        <DialogDescription className={cn("mt-2 leading-relaxed", verifying && "sr-only")}>{t("body")}</DialogDescription>
        {url && !verifying && <PastedVideo url={url} />}
        <div className={verifying ? "pr-6" : "mt-5"}><SignUp next={next} heading={false} onVerify={() => setVerifying(true)} /></div>
        <p className="mt-5 text-center text-sm text-muted-foreground">
          {tAuth("hasAccount")}{" "}
          <Link href={authPagePath("/sign-in", { next })} className="font-medium text-foreground underline underline-offset-4">{tAuth("signIn")}</Link>
        </p>
      </DialogContent>
    </Dialog>
  );
}

function PastedVideo({ url }: { url: string }) {
  const t = useTranslations("marketing.footage.start");
  const youtubeId = youtubeVideoId(url);
  const source = validateVideoSourceUrl(url).source;
  return (
    <div className="mt-5 flex items-center gap-3 rounded-2xl bg-muted p-2.5">
      {youtubeId && (
        // eslint-disable-next-line @next/next/no-img-element -- YouTube's own thumbnail
        <img src={`https://i.ytimg.com/vi/${youtubeId}/mqdefault.jpg`} alt="" width={96} height={54} className="aspect-video w-24 shrink-0 rounded-lg bg-border object-cover" />
      )}
      <div className="min-w-0 px-1">
        <p className="text-sm font-medium">{source ? t("fromSource", { source: VIDEO_SOURCE_LABELS[source] }) : t("yourVideo")}</p>
        <p className="truncate text-xs text-muted-foreground">{url.replace(/^https?:\/\/(www\.)?/i, "")}</p>
      </div>
    </div>
  );
}
