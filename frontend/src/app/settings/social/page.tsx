"use client";

import { Suspense, useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { useRouter, useSearchParams } from "next/navigation";
import { AlertIcon, InfoIcon, PlusIcon, RefreshIcon, SuccessIcon } from "@/components/icons";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { SocialProviderIcon } from "@/components/social-provider-icon";
import { YouTubeSmallIcon } from "@/components/youtube-icon";
import { PAGE_NARROW, PageHeader } from "@/components/app/page";
import { intlLocale } from "@/i18n/config";
import { useSession } from "@/lib/auth-client";
import { timeAgo } from "@/lib/generations";
import { cn } from "@/lib/utils";
import { socialSettingsKeys, useSocialSettings } from "@/lib/queries/settings-social";
import {
  PROVIDER_LABELS,
  connectionProfileUrl,
  connectionLabel,
  type SocialConnection,
  type SocialProviderStatus,
} from "@/lib/social";

const NO_PROVIDERS: SocialProviderStatus[] = [];
const NO_CONNECTIONS: SocialConnection[] = [];

function ConnectionStatusBadge({ status }: { status: SocialConnection["status"] }) {
  const t = useTranslations("social");
  if (status === "reauth_required") {
    return <Badge variant="destructive">{t("page.reconnectNeeded")}</Badge>;
  }
  return <Badge variant="outline">{status}</Badge>;
}

function PageSkeleton() {
  return (
    <main className={PAGE_NARROW}>
      <Skeleton className="h-64 w-full" />
    </main>
  );
}

function SocialSettingsContent() {
  const t = useTranslations("social");
  const locale = useLocale();
  const { data: session, isPending } = useSession();
  const router = useRouter();
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();
  const settings = useSocialSettings(session?.user?.id, t("page.loadError"));
  const providers = settings.data?.providers ?? NO_PROVIDERS;
  const connections = settings.data?.connections ?? NO_CONNECTIONS;
  const enabled = settings.data ? settings.data.enabled : null;
  const isFetching = settings.isPending;
  const [actionError, setError] = useState<string | null>(null);
  const error = actionError ?? (settings.isError ? settings.error.message || t("page.loadError") : null);
  const [notice, setNotice] = useState<string | null>(null);

  // Surface the result of an OAuth round-trip, then clean the URL.
  useEffect(() => {
    const connected = searchParams.get("connected");
    const account = searchParams.get("account");
    const oauthError = searchParams.get("error");
    if (!connected && !oauthError) return;
    if (connected) {
      const label = PROVIDER_LABELS[connected as keyof typeof PROVIDER_LABELS] ?? connected;
      setNotice(account ? t("page.connectedAs", { label, account }) : t("page.connectedNotice", { label }));
    }
    if (oauthError) {
      setError(oauthError);
    }
    router.replace("/settings/social");
  }, [searchParams, router, t]);

  const disconnect = useMutation({
    mutationFn: async (connection: SocialConnection) => {
      const response = await fetch(`/api/social/connections/${connection.id}`, { method: "DELETE" });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data?.detail || t("page.disconnectError"));
      }
    },
    onMutate: () => setError(null),
    // Kept pending until the list has reloaded, so the button stays disabled meanwhile.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: socialSettingsKeys.all }),
    onError: (err) => setError(err instanceof Error ? err.message : t("page.disconnectError")),
  });
  const disconnectingId = disconnect.isPending ? disconnect.variables.id : null;

  const handleDisconnect = (connection: SocialConnection) => {
    const confirmKey = connection.provider === "youtube" ? "page.disconnectConfirmYoutube" : "page.disconnectConfirm";
    if (!window.confirm(t(confirmKey, { account: connectionLabel(connection) }))) {
      return;
    }
    disconnect.mutate(connection);
  };

  if (isPending) {
    return <PageSkeleton />;
  }

  if (!session?.user) {
    return (
      <main className="mx-auto max-w-md px-4 py-24 text-center">
        <p className="mb-4 text-muted-foreground">{t("page.signInBody")}</p>
        <Link href="/sign-in">
          <Button>{t("page.signIn")}</Button>
        </Link>
      </main>
    );
  }

  if (isFetching && enabled === null) {
    return <PageSkeleton />;
  }

  if (enabled !== true) {
    return (
      <main className={PAGE_NARROW}>
        <PageHeader title={t("page.title")} description={error ?? t("page.unavailable")} />
      </main>
    );
  }

  // Accounts sit under their platform. A platform the server no longer lists still shows what is connected to it.
  const platforms = [
    ...[...providers].sort((a, b) => Number(b.configured) - Number(a.configured)).map((provider) => ({ id: provider.provider, provider })),
    ...[...new Set(connections.map((connection) => connection.provider))]
      .filter((id) => !providers.some((provider) => provider.provider === id))
      .map((id) => ({ id, provider: null })),
  ];
  const dateFormat = new Intl.DateTimeFormat(intlLocale(locale), { dateStyle: "medium" });

  return (
    <main className={PAGE_NARROW}>
      <PageHeader title={t("page.title")} description={t("page.intro")} />

      <div className="mt-8 space-y-3 empty:hidden">
        {error && (
          <Alert variant="destructive">
            <AlertIcon className="h-4 w-4" />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {notice && (
          <Alert>
            <SuccessIcon className="h-4 w-4" />
            <AlertDescription>{notice}</AlertDescription>
          </Alert>
        )}
        {!isFetching && providers.some((provider) => provider.paused) && (
          <Alert>
            <AlertIcon className="h-4 w-4" />
            <AlertDescription>{t("page.tiktokPaused")}</AlertDescription>
          </Alert>
        )}
      </div>

      <div className="mt-10">
        <section data-tour="social-connect" aria-label={t("page.title")}>
          {isFetching ? (
            <Skeleton className="h-40 w-full" />
          ) : (
            <>
            {connections.length === 0 && <p className="mb-6 text-sm text-muted-foreground">{t("page.none")}</p>}
            <ul className="space-y-8">
              {platforms.map(({ id, provider }) => {
                const accounts = connections.filter((connection) => connection.provider === id);
                const name = provider?.display_name ?? PROVIDER_LABELS[id];
                return (
                  <li key={id}>
                    <div className="flex min-h-8 items-center gap-1.5">
                      {/* The heading names the platform, so its logo is only a picture. */}
                      <span aria-hidden className={cn("mr-1 flex w-5 shrink-0 justify-center", provider && !provider.configured && "text-muted-foreground")}>
                        {id === "youtube" ? <YouTubeSmallIcon size={14} href={null} /> : <SocialProviderIcon provider={id} className="size-[1.125rem]" />}
                      </span>
                      <h3 className={cn("text-[15px] font-semibold", provider && !provider.configured && "text-muted-foreground")}>{name}</h3>
                      {provider && (
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <button
                              type="button"
                              aria-label={t("page.platformDetails", { platform: name })}
                              className="inline-flex size-7 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                            >
                              <InfoIcon className="size-3.5" aria-hidden="true" />
                            </button>
                          </TooltipTrigger>
                          <TooltipContent>
                            <div className="space-y-1.5">
                              {!provider.configured && <p>{provider.paused ? t("page.tiktokPaused") : t("page.verificationNote")}</p>}
                              <p>{t(`page.${provider.provider}Note`)}</p>
                            </div>
                          </TooltipContent>
                        </Tooltip>
                      )}
                      {provider && (provider.configured ? (
                        <Button asChild size="sm" variant={accounts.length > 0 ? "outline" : "default"} className="ml-auto">
                          <a href={`/api/social/connect/${id}`}><PlusIcon className="size-4" />{t("page.connect")}</a>
                        </Button>
                      ) : (
                        <span className="ml-auto text-[13px] text-muted-foreground">{provider.paused ? t("page.paused") : t("page.comingSoon")}</span>
                      ))}
                    </div>
                    {accounts.length > 0 && (
                      <ul className="mt-2 space-y-1">
                        {accounts.map((connection) => {
                          const profile = connectionProfileUrl(connection);
                          return (
                            <li key={connection.id} className="flex flex-wrap items-center gap-3 py-1.5">
                              <Avatar className="h-9 w-9">
                                {connection.avatar_url && <AvatarImage src={connection.avatar_url} alt="" />}
                                <AvatarFallback>
                                  {(connection.display_name || connection.username || "?").slice(0, 1).toUpperCase()}
                                </AvatarFallback>
                              </Avatar>
                              <div className="min-w-0 flex-1">
                                <div className="flex flex-wrap items-center gap-2 text-sm font-medium">
                                  {profile ? (
                                    <a href={profile} target="_blank" rel="noreferrer" className="truncate underline-offset-4 hover:underline">{connectionLabel(connection)}</a>
                                  ) : (
                                    <span className="truncate">{connectionLabel(connection)}</span>
                                  )}
                                  {/* Being listed means connected; only a problem needs a label. */}
                                  {connection.status !== "active" && <ConnectionStatusBadge status={connection.status} />}
                                </div>
                                {connection.provider === "youtube" && connection.last_refreshed_at ? (
                                  <p className="mt-0.5 text-xs text-muted-foreground" data-testid="connection-updated">
                                    {t("page.channelUpdated", { ago: timeAgo(connection.last_refreshed_at, locale) })}
                                  </p>
                                ) : connection.created_at ? (
                                  <p className="mt-0.5 text-xs text-muted-foreground">{t("page.connectedOn", { date: dateFormat.format(new Date(connection.created_at)) })}</p>
                                ) : null}
                                {connection.status === "reauth_required" && connection.last_error && (
                                  <p className="mt-1 text-xs text-destructive">{connection.last_error}</p>
                                )}
                              </div>
                              {connection.status === "reauth_required" && (
                                <Button asChild size="sm" variant="outline">
                                  <a href={`/api/social/connect/${connection.provider}`}><RefreshIcon className="size-4" />{t("page.reconnect")}</a>
                                </Button>
                              )}
                              <Button
                                size="sm"
                                variant="ghost"
                                className="-mr-3 text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                                disabled={disconnectingId === connection.id}
                                onClick={() => handleDisconnect(connection)}
                              >
                                {t("page.disconnect")}
                              </Button>
                            </li>
                          );
                        })}
                      </ul>
                    )}
                  </li>
                );
              })}
            </ul>
            </>
          )}
        </section>
      </div>
    </main>
  );
}

export default function SocialSettingsPage() {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <SocialSettingsContent />
    </Suspense>
  );
}
