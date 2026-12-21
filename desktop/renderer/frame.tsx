"use client";

import "./frame.css";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";
import { ClipCutAnimation } from "@/components/auth/clip-cut-animation";
import {
  ArrowLeftRight,
  ChevronLeft,
  ChevronRight,
  Cloud,
  HardDrive,
  Loader2,
  WifiOff,
} from "lucide-react";

type Mode = "hosted" | "local";
type FrameProps = { children: ReactNode; mode: Mode };
type Platform = "mac" | "windows" | "linux";

type DesktopWindow = Window & {
  workspace?: { switchMode?: () => unknown };
  navigation?: EventTarget & { canGoBack?: boolean; canGoForward?: boolean };
};

const desktopWindow = () => window as DesktopWindow;

function detectPlatform(): Platform {
  if (typeof navigator === "undefined") return "mac";
  const p = `${navigator.platform} ${navigator.userAgent}`.toLowerCase();
  if (p.includes("mac")) return "mac";
  if (p.includes("win")) return "windows";
  return "linux";
}

const MODE_LABEL: Record<Mode, { short: string; long: string; other: string }> = {
  hosted: { short: "Cloud", long: "SupoClip Cloud", other: "local workspace" },
  local: { short: "Local", long: "Local workspace", other: "SupoClip Cloud" },
};

/* ------------------------------------------------------------------ hooks */

function useHistoryState() {
  const [state, setState] = useState({ back: false, forward: false });

  useEffect(() => {
    const nav = desktopWindow().navigation;
    const update = () =>
      setState({
        back: nav?.canGoBack ?? window.history.length > 1,
        forward: nav?.canGoForward ?? true,
      });
    update();
    nav?.addEventListener("currententrychange", update);
    window.addEventListener("popstate", update);
    return () => {
      nav?.removeEventListener("currententrychange", update);
      window.removeEventListener("popstate", update);
    };
  }, []);

  return state;
}

function usePageTitle() {
  const [title, setTitle] = useState("");

  useEffect(() => {
    const read = () => {
      const raw = document.title.trim();
      const clean = raw
        .replace(/\s*[|·–—-]\s*SupoClip\s*$/i, "")
        .replace(/^SupoClip\s*[|·–—-]\s*/i, "")
        .trim();
      setTitle(/^supoclip$/i.test(clean) ? "" : clean);
    };
    read();
    const observer = new MutationObserver(read);
    observer.observe(document.head, { childList: true, subtree: true, characterData: true });
    return () => observer.disconnect();
  }, []);

  return title;
}

function useWindowFlags() {
  const [focused, setFocused] = useState(true);
  const [online, setOnline] = useState(true);

  useEffect(() => {
    setFocused(document.hasFocus());
    setOnline(navigator.onLine);
    const on = () => setFocused(true);
    const off = () => setFocused(false);
    const up = () => setOnline(true);
    const down = () => setOnline(false);
    window.addEventListener("focus", on);
    window.addEventListener("blur", off);
    window.addEventListener("online", up);
    window.addEventListener("offline", down);
    return () => {
      window.removeEventListener("focus", on);
      window.removeEventListener("blur", off);
      window.removeEventListener("online", up);
      window.removeEventListener("offline", down);
    };
  }, []);

  return { focused, online };
}

/** Cmd+[ / Cmd+] on macOS, Alt+←/→ elsewhere, and mouse side buttons. */
function useNavigationShortcuts(platform: Platform) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mac = platform === "mac";
      const back = mac ? e.metaKey && e.key === "[" : e.altKey && e.key === "ArrowLeft";
      const fwd = mac ? e.metaKey && e.key === "]" : e.altKey && e.key === "ArrowRight";
      if (!back && !fwd) return;
      e.preventDefault();
      if (back) window.history.back();
      else window.history.forward();
    };
    const onMouse = (e: MouseEvent) => {
      if (e.button === 3) {
        e.preventDefault();
        window.history.back();
      } else if (e.button === 4) {
        e.preventDefault();
        window.history.forward();
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mouseup", onMouse);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mouseup", onMouse);
    };
  }, [platform]);
}

function useWorkspaceSwitch() {
  const [pending, setPending] = useState(false);
  const [available, setAvailable] = useState(false);
  useEffect(() => setAvailable(!!desktopWindow().workspace?.switchMode), []);

  const switchMode = useCallback(async () => {
    const workspace = desktopWindow().workspace;
    if (!workspace?.switchMode || pending) return;
    setPending(true);
    try {
      await workspace.switchMode();
    } finally {
      setPending(false);
    }
  }, [pending]);

  return { switchMode, pending, available };
}

/* ------------------------------------------------------------------ brand */

function BrandMark({ className }: { className?: string }) {
  // eslint-disable-next-line @next/next/no-img-element -- bundled renderer has no image loader
  return <img src="/logo.png" alt="" width={24} height={24} className={className} draggable={false} />;
}

/* --------------------------------------------------------------- titlebar */

function Titlebar({ mode }: { mode: Mode }) {
  const [platform, setPlatform] = useState<Platform>("mac");
  useEffect(() => setPlatform(detectPlatform()), []);

  const history = useHistoryState();
  const title = usePageTitle();
  const { online } = useWindowFlags();
  const workspace = useWorkspaceSwitch();
  useNavigationShortcuts(platform);

  const label = MODE_LABEL[mode];
  const ModeIcon = mode === "hosted" ? Cloud : HardDrive;
  const backHint = platform === "mac" ? "⌘[" : "Alt+←";
  const fwdHint = platform === "mac" ? "⌘]" : "Alt+→";

  return (
    <header className="dsk-titlebar" data-platform={platform}>
      <div className="dsk-titlebar-side dsk-titlebar-left">
        {platform === "mac" && <div className="dsk-traffic-space" />}
        <div className="dsk-nav">
          <button
            type="button"
            className="dsk-icon-btn"
            onClick={() => window.history.back()}
            disabled={!history.back}
            aria-label="Back"
            title={`Back (${backHint})`}
          >
            <ChevronLeft />
          </button>
          <button
            type="button"
            className="dsk-icon-btn"
            onClick={() => window.history.forward()}
            disabled={!history.forward}
            aria-label="Forward"
            title={`Forward (${fwdHint})`}
          >
            <ChevronRight />
          </button>
        </div>
      </div>

      <div className="dsk-titlebar-center">
        <BrandMark className="dsk-mark" />
        <span className="dsk-brand">SupoClip</span>
        {title && (
          <>
            <span className="dsk-title-sep" aria-hidden="true" />
            <span className="dsk-title">{title}</span>
          </>
        )}
      </div>

      <div className="dsk-titlebar-side dsk-titlebar-right">
        {mode === "hosted" && !online && (
          <span className="dsk-offline" title="You're offline. Changes sync when you reconnect.">
            <WifiOff />
            Offline
          </span>
        )}
        <button
          type="button"
          className="dsk-workspace"
          data-mode={mode}
          onClick={workspace.switchMode}
          disabled={!workspace.available || workspace.pending}
          title={`${label.long}. Click to switch to the ${label.other}.`}
        >
          {workspace.pending ? <Loader2 className="dsk-spin" /> : <ModeIcon />}
          <span>{label.short}</span>
          <ArrowLeftRight className="dsk-workspace-swap" />
        </button>
        {platform !== "mac" && <div className="dsk-controls-space" />}
      </div>
    </header>
  );
}

/* ------------------------------------------------------------------ frame */

export function DesktopFrame({ children, mode }: FrameProps) {
  const { focused } = useWindowFlags();

  return (
    <div className="dsk-root" data-mode={mode} data-focused={focused ? "true" : "false"}>
      <Titlebar mode={mode} />
      <div className="dsk-content">
        <div className="dsk-scroll">{children}</div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------- auth */

/** The footer line each web auth page puts under its form (same keys as the app/ pages). */
function AuthFooter({ pathname }: { pathname: string }) {
  const t = useTranslations("auth");
  const [lead, href, link] = pathname.startsWith("/sign-up")
    ? ([t("signUpPage.hasAccount"), "/sign-in", t("signUpPage.signIn")] as const)
    : pathname.startsWith("/forgot-password")
      ? ([t("forgotPage.remembered"), "/sign-in", t("forgotPage.signIn")] as const)
      : pathname.startsWith("/reset-password")
        ? ([t("resetPage.back"), "/sign-in", t("resetPage.signIn")] as const)
        : ([t("signInPage.noAccount"), "/sign-up", t("signInPage.signUp")] as const);

  return (
    <>
      {lead}{" "}
      <Link href={href} className="dsk-auth-link">
        {link}
      </Link>
    </>
  );
}

/** Mirrors the web AuthFrame: form on the left, charcoal product showcase on the right. */
export function DesktopAuth({ children, mode }: FrameProps) {
  const t = useTranslations("auth");
  const pathname = usePathname() ?? "";
  const workspace = useWorkspaceSwitch();
  const label = MODE_LABEL[mode];
  const OtherIcon = mode === "hosted" ? HardDrive : Cloud;

  return (
    <div className="dsk-auth" data-mode={mode}>
      <main className="dsk-auth-main">
        <Link href="/" className="dsk-auth-brand">
          <BrandMark className="dsk-auth-brand-mark" />
          SupoClip
        </Link>
        <div className="dsk-auth-panel">
          <div className="dsk-auth-form">{children}</div>
          <p className="dsk-auth-footer">
            <AuthFooter pathname={pathname} />
          </p>
          {workspace.available && (
            <button
              type="button"
              className="dsk-auth-mode-switch"
              onClick={workspace.switchMode}
              disabled={workspace.pending}
              title={`You're using the ${label.long}. Switch to the ${label.other}.`}
            >
              {workspace.pending ? <Loader2 className="dsk-spin" /> : <OtherIcon />}
              Switch to the {label.other}
            </button>
          )}
        </div>
      </main>

      <aside className="dsk-auth-showcase">
        <div className="dsk-auth-showcase-glow" aria-hidden="true" />
        <div className="dsk-auth-showcase-inner">
          <p className="dsk-auth-headline">
            {t("frame.headline")}
            <br />
            <span className="dsk-auth-headline-muted">{t("frame.headlineMuted")}</span>
          </p>
          <div className="dsk-auth-animation">
            <ClipCutAnimation />
          </div>
          <p className="dsk-auth-caption">{t("frame.caption")}</p>
        </div>
      </aside>
    </div>
  );
}
