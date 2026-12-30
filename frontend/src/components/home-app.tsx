"use client";

import { PebbleIcon } from "@/components/agent/agent-mark";
import { useState, useRef, useEffect, useCallback, useMemo, useId } from "react";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import {
  AlertIcon, ArrowRightIcon, ArrowUpIcon, CheckIcon,
  ChevronDownIcon, ClipIcon, CloseIcon, InfoIcon, LoadingIcon,
  MessageIcon, PlusIcon, SparklesIcon, TopicIcon, UploadIcon, VideoIcon,
} from "@/components/icons";
import { CaptionSizeControl } from "@/components/caption-size-control";
import { ComposerSettings } from "@/components/composer-settings";
import { Disclosure } from "@/components/disclosure";
import { CaptionStyleCanvas, CaptionStyleTiles, type CaptionStyleOption } from "@/components/caption-style-tiles";
import { EditIntensity, useEditStylesInfo } from "@/components/edit-intensity";
import { OUTPUT_FORMATS, parseCreateSettings, type CreateSettings, type LengthWorkflow, type OutputFormat } from "@/lib/create-settings";
import { VideoSourceIcon } from "@/components/video-source-icon";
import { YouTubeSmallIcon } from "@/components/youtube-icon";
import { availableWorkflows, useWorkflowsInfo, WorkflowPicker } from "@/components/workflow-picker";
import { changedSettings, invalidSetting, WorkflowAdvancedSettings, type AdvancedValues } from "@/components/workflow-advanced";
import { FONT_SEARCH_THRESHOLD, formatUploadLimit, getYouTubeThumbnailUrl, maxVideoUploadBytes, readVideoDuration, uploadVideoFile, validateVideoSourceUrl } from "@/lib/video-upload";
import { AppShell } from "@/components/app/app-shell";
import { GenerationCard } from "@/components/app/generation-card";
import { VideoDownloadStatus } from "@/components/app/video-download-status";
import { ClipPartRow } from "@/components/clip-part-row";
import { SourceRangePicker } from "@/components/source-range-picker";
import { LiveStreamPanel, useLiveSubmitLabel, type LiveUpgrade } from "@/components/live-stream-panel";
import { defaultLiveChoice, LIVE_REQUIRES_CREATOR, liveOfferFromError, liveSourceFields, type LiveChoice, type LiveOffer } from "@/lib/live-clipping";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { PaymentFailedBanner } from "@/components/payment-failed-banner";
import { SubscriptionCancelBanner } from "@/components/subscription-cancel-banner";
import { emitPebble } from "@/lib/pebble-events";
import { UpgradeDialog, UpgradeNudge, getUpgradeState, memberLimitReason, upgradeReasonForError, useBillingPlanText, type UpgradeReason } from "@/components/billing/upgrade-prompt";
import { getPublicBillingPlans, type PublicBillingPlan } from "@/lib/billing-plans";
import { Skeleton } from "@/components/ui/skeleton";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Switch } from "@/components/ui/switch";
import { Kbd } from "@/components/ui/kbd";
import { useSession } from "@/lib/auth-client";
import { usePageRestored } from "@/hooks/use-page-restored";
import { billingSummaryKey, useBillingSummary, type BillingSummary } from "@/hooks/use-billing-summary";
import { useTeamRole, type TeamRole } from "@/hooks/use-workspace";
import { workspaceAllowance } from "@/lib/workspace-usage";
import { billingPlanMessageKey } from "@/lib/billing-plans";
import { hasPaidAccess } from "@/lib/subscription-status";
import { trackEvent } from "@/lib/analytics";
import { startUpgrade } from "@/lib/start-upgrade";
import { track, trackTillyGoal } from "@/lib/datafast";
import { taskPathFromCreate } from "@/lib/task-create";
import { formatSupportMessage, parseApiError, type ApiErrorInfo } from "@/lib/api-error";
import { ComposerPresets } from "@/components/branding/composer-presets";
import { LogoControls } from "@/components/branding/logo-controls";
import { LogoLayer } from "@/components/branding/logo-layer";
import { logoUrl, type LogoPlacement } from "@/lib/brand-logo";
import { fetchPresets, lookFromPreset, presetKeys, type ClipPreset, type PresetLook } from "@/lib/clip-presets";
import { buildFontOptionsPayload, FONT_TEMPLATE_DEFAULT_VALUE, savedCaptionDefaults, STOCK_FONT_DEFAULTS } from "@/lib/font-options";
import type { GenerationSummary } from "@/lib/generations";
import { createOptionKeys, fetchBrollProvider, fetchFonts } from "@/lib/queries/create-options";
import { useGenerations } from "@/lib/queries/generations";
import { useFeatureFlag } from "@/lib/queries/feature-flags";
import { CLIP_LENGTHS, isClipLength, type ClipLength } from "@/lib/clip-duration";
import {
  INSTRUCTIONS_MAX_CHARS, isWorkflow, MIN_SOURCE_SECONDS, normalizeTopic, PART_COUNT_OPTIONS, TOPIC_MAX_CHARS, topicIssue,
  WORKFLOW_STORAGE_KEY, type Workflow, type WorkflowOptions, type WorkflowRequestErrorCode,
} from "@/lib/workflows";
import { detectWorkflowIntent, looksLikeInstruction, splitSourceAndInstructions, type WorkflowIntent } from "@/lib/workflow-intent";
import { cn } from "@/lib/utils";
import { coversWholeSource, DEFAULT_MIN_RANGE_SECONDS, defaultSourceRange, fittingSourceLimits, sourceRangeFields, sourceRangeProblem, tooLongRangeOffer, type SourceRange } from "@/lib/source-range";
import { checkableLink, fetchSourceCheck, fetchUploadCheck, isLiveOnlyLink, lengthProblemForError, liveChannelVideosUrl, partLimitsForCheck, rangeOfferForCheck, SOURCE_CHECK_DELAY_MS, type LengthProblem, type PartsOffer } from "@/lib/source-check";
import { checkoutOutcome, clearPendingGeneration, coversWholeVideo, planCoversPending, readPendingGeneration, RESUME_RETURN_PATH, savePendingGeneration, type CheckoutOutcome, type PendingGeneration } from "@/lib/pending-generation";
import { useAwaitPlanChange } from "@/lib/queries/settings-preferences";
import { formatMoney, useProratedUpgradePrice } from "@/lib/queries/upgrade-preview";
import { FontSelectOption, type FontOption } from "@/components/font-select-option";
import { DEFAULT_EDIT_STYLE, isFxTemplate, type EditStyle } from "@/lib/fx/core/types";
import { editStylePreference, fxCreateFields, offeredFxTemplates, sendableCaptionTemplate, withFleeceDefault, withPickedCaptions } from "@/lib/fx/edit-style-request";

const NO_FONTS: FontOption[] = [];
const NO_TEMPLATES: CaptionTemplate[] = [];

/** Recent generations on the home screen. */
const RECENT_COUNT = 8;

async function fetchCaptionTemplates(includeFx: boolean): Promise<CaptionTemplate[]> {
  const response = await fetch(includeFx ? "/api/caption-templates?include=fx" : "/api/caption-templates");
  if (!response.ok) throw new Error(`Failed to load caption templates (${response.status})`);
  const data = (await response.json()) as { templates?: CaptionTemplate[] } | null;
  return data?.templates || [];
}

interface CaptionTemplate {
  id: string;
  name: string;
  description: string;
  animation: string;
  font_family?: string;
  font_size?: number;
  font_color?: string;
  highlight_color?: string;
  /** Animated (dynamic edits) templates, listed only with `?include=fx`. */
  fx?: boolean;
}


const FRAMING_IDS = OUTPUT_FORMATS;

const COLOR_SWATCHES = ["#FFFFFF", "#000000", "#FFD700", "#FF6B6B", "#4ECDC4", "#45B7D1"];

type PartCount = "auto" | number;
const SETTINGS_SAVE_DELAY_MS = 500;

// Here the length chip sets each part's or the whole video's length, not the saved clip length.
const WORKFLOW_LENGTHS: ReadonlySet<Workflow> = new Set<Workflow>(["series", "recap", "trailer"]);
const INSTRUCTIONS_COUNTER_FROM = 400;
// Every create rejection the form can explain in the user's language.
const WORKFLOW_ERROR_CODES: Record<WorkflowRequestErrorCode, true> = {
  INVALID_WORKFLOW: true, INVALID_WORKFLOW_OPTIONS: true, TOPIC_REQUIRED: true, TOPIC_TOO_LONG: true,
  INVALID_PART_COUNT: true, INSTRUCTIONS_TOO_LONG: true, INVALID_WORKFLOW_SETTING: true, WORKFLOW_NOT_AVAILABLE: true, SOURCE_TOO_SHORT_FOR_SERIES: true,
  TOO_MANY_PARTS: true, SOURCE_TOO_SHORT_FOR_RECAP: true, SOURCE_TOO_SHORT_FOR_TRAILER: true, SOURCE_TOO_SHORT_FOR_TOPIC: true,
};

const SOURCE_TOO_SHORT_CODES = {
  series: "SOURCE_TOO_SHORT_FOR_SERIES",
  topic: "SOURCE_TOO_SHORT_FOR_TOPIC",
  recap: "SOURCE_TOO_SHORT_FOR_RECAP",
  trailer: "SOURCE_TOO_SHORT_FOR_TRAILER",
} as const satisfies Record<Exclude<Workflow, "highlights">, WorkflowRequestErrorCode>;

/** A request typed into the link box, and how to put things back. */
type UrlRescue =
  // `url` null: the link box already holds what the user put there, so Undo leaves it.
  | { kind: "moved"; text: string; undo: { url: string | null; instructions: string; open: boolean } }
  | { kind: "notALink"; text: string };

function storedWorkflow(): Workflow {
  try {
    const stored = window.localStorage.getItem(WORKFLOW_STORAGE_KEY);
    return isWorkflow(stored) ? stored : "highlights";
  } catch {
    return "highlights";
  }
}

function formatDuration(seconds: number) {
  const total = Math.round(seconds);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

function appendInstruction(current: string, addition: string) {
  const base = current.trim();
  if (!base) return addition;
  return base.includes(addition) ? current : `${base}\n${addition}`;
}

/** "h", "https:/", "https://": the start of a link someone is typing. */
function isLinkInProgress(value: string) {
  const typed = value.trim().toLowerCase();
  return "https://".startsWith(typed) || "http://".startsWith(typed) || /^https?:\/\//.test(typed);
}

function excerpt(text: string, max = 60) {
  const characters = [...text];
  return characters.length > max ? `${characters.slice(0, max - 1).join("").trimEnd()}…` : text;
}

function formatBytes(bytes: number) {
  if (bytes > 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
  return `${Math.max(1, Math.round(bytes / 1e6))} MB`;
}

function greetingText(t: ReturnType<typeof useTranslations<"home">>, name?: string | null) {
  const hour = new Date().getHours();
  const key = hour < 5 ? "upLate" : hour < 12 ? "goodMorning" : hour < 18 ? "goodAfternoon" : "goodEvening";
  const part = t(`greeting.${key}`);
  const first = name?.trim().split(/\s+/)[0];
  return first ? t("greeting.named", { greeting: part, name: first }) : part;
}

export default function HomeApp({ agentMoved = false, preview }: {
  /** They knew the agent as this page and haven't opened Chat yet: say where it is. */
  agentMoved?: boolean;
  /** Agent's onboarding: this account's first clip from its own video is free (onboarding/preview.py). */
  preview?: { active: boolean };
} = {}) {
  const t = useTranslations("home");
  const tCommon = useTranslations("common");
  const [url, setUrl] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [statusMessage, setStatusMessage] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const urlInputRef = useRef<HTMLInputElement | null>(null);
  const { data: session, isPending } = useSession();
  const sourceType: "youtube" | "upload" = file ? "upload" : "youtube";

  // Font customization states — null means "use the caption template's own value"
  const [fontFamily, setFontFamily] = useState<string | null>(null);
  const [fontSize, setFontSize] = useState<number | null>(null);
  const [fontColor, setFontColor] = useState<string | null>(null);
  const [fontSearch, setFontSearch] = useState("");
  const [isUploadingFont, setIsUploadingFont] = useState(false);
  const fontUploadInputRef = useRef<HTMLInputElement | null>(null);

  const [captionTemplate, setCaptionTemplate] = useState("default");
  // Dynamic edits: offered only when the server says the flag is on for this user (`enabled === true`).
  const editStylesInfo = useEditStylesInfo(Boolean(session?.user?.id));
  const fxEnabled = editStylesInfo?.enabled === true;
  const fleece = fxEnabled && editStylesInfo?.graphics_available === true;
  const [pickedEdits, setEditStyle] = useState<EditStyle>(DEFAULT_EDIT_STYLE);
  // Every clip of an account that has Fleece is made with it: an "off" from before, or from a preset, doesn't count.
  const editStyle = fleece ? withFleeceDefault(pickedEdits) : pickedEdits;
  /** A caption setting changed by the person themselves: from then on theirs count, not the ones a preset learned. */
  const byHand = <T,>(set: (value: T) => void) => (value: T) => { set(value); setEditStyle(withPickedCaptions); };
  const [outputFormat, setOutputFormat] = useState<OutputFormat>("vertical");
  const [clipLength, setClipLength] = useState<ClipLength>("auto");
  const [clipLengthSaveError, setClipLengthSaveError] = useState(false);
  const [isClipLengthLoading, setIsClipLengthLoading] = useState(false);
  const clipLengthEdited = useRef(false);
  const clipLengthSave = useRef<Promise<unknown>>(Promise.resolve());
  const [addSubtitles, setAddSubtitles] = useState(true);
  const [includeBroll, setIncludeBroll] = useState(false);
  const [cutLongPauses, setCutLongPauses] = useState(true);
  const [pauseThresholdMs, setPauseThresholdMs] = useState("1200");
  const [removeFillerWords, setRemoveFillerWords] = useState(true);
  const [filteredWords, setFilteredWords] = useState("");
  // The show's logo, and the saved preset the settings came from (with the version applied, so a teammate's change is picked up).
  const [logo, setLogo] = useState<LogoPlacement | null>(null);
  const [presetRef, setPresetRef] = useState<CreateSettings["preset"] | null>(null);
  const [presetsOpen, setPresetsOpen] = useState(false);

  // What to make. Hidden, and always plain highlights, unless the server enables workflows.
  const router = useRouter();
  const searchParams = useSearchParams();
  const workflowsInfo = useWorkflowsInfo(Boolean(session?.user?.id));
  const offeredWorkflows = useMemo(() => availableWorkflows(workflowsInfo), [workflowsInfo]);
  const workflowsEnabled = workflowsInfo?.enabled === true;
  const [workflow, setWorkflow] = useState<Workflow>(storedWorkflow);
  const initialWorkflow = useRef(workflow);
  const [settingsLoaded, setSettingsLoaded] = useState(false);
  const [topic, setTopic] = useState("");
  const [showTopicIssue, setShowTopicIssue] = useState(false);
  const [partCount, setPartCount] = useState<PartCount>("auto");
  // Per workflow, like Advanced: a long part and a long recap are different choices.
  const [workflowLengths, setWorkflowLengths] = useState<Partial<Record<LengthWorkflow, ClipLength>>>({});
  const [instructions, setInstructions] = useState("");
  const [instructionsOpen, setInstructionsOpen] = useState(false);
  // The less-used settings stay folded away; null = closed unless something in them is already set.
  const [customizeOpen, setCustomizeOpen] = useState<boolean | null>(null);
  const [cleanupMoreOpen, setCleanupMoreOpen] = useState<boolean | null>(null);
  // Per workflow: settings mean different things in each, and switching back keeps them.
  const [advancedByWorkflow, setAdvancedByWorkflow] = useState<Partial<Record<Workflow, AdvancedValues>>>({});
  const [sourceSeconds, setSourceSeconds] = useState<number | null>(null);
  const [rescue, setRescue] = useState<UrlRescue | null>(null);
  const [suggestion, setSuggestion] = useState<WorkflowIntent | null>(null);
  const topicInputRef = useRef<HTMLInputElement | null>(null);
  const instructionsRef = useRef<HTMLTextAreaElement | null>(null);
  const pastedIntoUrl = useRef(false);
  // The text the user put back with Undo: leave it alone from then on.
  const keptAsTyped = useRef<string | null>(null);
  // When the link box was last held back for the user to look (a suggestion or a request without a link).
  const heldAt = useRef(0);
  const durationFile = useRef<File | null>(null);
  const activeWorkflow: Workflow = workflowsEnabled && offeredWorkflows.has(workflow) ? workflow : "highlights";
  // A saved series is plain highlights until the server says otherwise, and
  // submitting that early would charge for the wrong thing.
  const awaitingWorkflows = workflowsInfo === null && workflow !== "highlights";
  const advancedSchema = workflowsInfo?.workflows.find((entry) => entry.id === activeWorkflow)?.settings ?? [];
  // Some workflows can be open to everyone while customizing highlights stays limited.
  const instructionsOffered = workflowsEnabled
    && workflowsInfo?.workflows.find((entry) => entry.id === activeWorkflow)?.customizable !== false;
  const advancedValues = advancedByWorkflow[activeWorkflow] ?? {};
  const advancedChanges = workflowsEnabled ? changedSettings(advancedSchema, advancedValues) : {};
  const advancedCount = Object.keys(advancedChanges).length;
  const advancedProblem = workflowsEnabled ? invalidSetting(advancedSchema, advancedValues) : null;
  const usesWorkflowLength = WORKFLOW_LENGTHS.has(activeWorkflow);
  const lengthWorkflow = activeWorkflow as LengthWorkflow;
  const workflowLength: ClipLength = workflowLengths[lengthWorkflow] ?? "auto";
  const setWorkflowLength = (length: ClipLength) => setWorkflowLengths((current) => ({ ...current, [lengthWorkflow]: length }));

  const requestedWorkflow = searchParams.get("workflow");
  useEffect(() => {
    // "/?workflow=series" from the command palette: pick it, then tidy the address bar.
    if (!isWorkflow(requestedWorkflow)) return;
    setWorkflow(requestedWorkflow);
    router.replace("/", { scroll: false });
  }, [requestedWorkflow, router]);

  // "/?presets=open": back from learning styles, with the new presets in the menu.
  const showPresets = searchParams.get("presets") === "open";
  useEffect(() => {
    if (!showPresets) return;
    setPresetsOpen(true);
    router.replace("/", { scroll: false });
  }, [showPresets, router]);

  useEffect(() => {
    try { window.localStorage.setItem(WORKFLOW_STORAGE_KEY, workflow); } catch { /* storage blocked: still works for this visit */ }
  }, [workflow]);

  // The library's cache: shared with /list and the command palette, and live while a generation is processing.
  const generations = useGenerations(session?.user?.id);
  const recent = useMemo<GenerationSummary[] | null>(() => {
    if (generations.data) return generations.data.slice(0, RECENT_COUNT);
    return generations.isError ? [] : null;
  }, [generations.data, generations.isError]);
  const [billingSummary, updateBillingSummary] = useBillingSummary(Boolean(session?.user?.id));
  const [upgradeReason, setUpgradeReason] = useState<UpgradeReason | null>(null);
  const [lastUpgradeReason, setLastUpgradeReason] = useState<UpgradeReason>({ kind: "start" });
  const openUpgrade = useCallback((reason: UpgradeReason) => {
    setLastUpgradeReason(reason);
    setUpgradeReason(reason);
  }, []);
  const youtubeThumbnailUrl = sourceType === "youtube" ? getYouTubeThumbnailUrl(url) : null;
  // Brand mark of the pasted link; a neutral link icon until it is recognised.
  const urlSource = url.trim() ? validateVideoSourceUrl(url).source : undefined;
  // A source over the plan's per-video limit: clip a part of it instead (see `tooLongPanel`).
  // `uploadedUrl` keeps a file that was already uploaded, so picking a part doesn't upload it again.
  // `partsOffer`: the whole video can be clipped as a row of parts instead (Creator), from the length check.
  const [rangeOffer, setRangeOffer] = useState<{ durationSeconds: number; maxSeconds: number; minSeconds: number; uploadedUrl?: string; partsOffer?: PartsOffer } | null>(null);
  const [sourceRange, setSourceRange] = useState<SourceRange | null>(null);
  const rangePanelRef = useRef<HTMLElement | null>(null);
  // A source the plan takes whole can still be clipped in part: a link's length from the paste
  // check, and the part once it is switched on (null = the whole video).
  const [linkLimits, setLinkLimits] = useState<ReturnType<typeof partLimitsForCheck>>(null);
  const [pickedPart, setPickedPart] = useState<SourceRange | null>(null);
  const clipPartRef = useRef<HTMLDivElement | null>(null);
  // Whether the limit was found when the link was pasted or only on Generate (analytics).
  const lengthDetectedOn = useRef<"paste" | "generate">("generate");
  const offerRange = useCallback((offer: NonNullable<typeof rangeOffer>) => {
    setRangeOffer(offer);
    setSourceRange(defaultSourceRange(offer));
    requestAnimationFrame(() => rangePanelRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }));
  }, []);
  // The link is a stream that is live right now (Creator plan): clip its newest part, or keep clipping.
  const [liveOffer, setLiveOffer] = useState<LiveOffer | null>(null);
  const [liveChoice, setLiveChoice] = useState<LiveChoice | null>(null);
  const livePanelRef = useRef<HTMLElement | null>(null);
  const liveSubmitLabel = useLiveSubmitLabel(liveOffer, liveChoice);
  // Creator accounts (with live clipping on) learn they can paste a channel that is live.
  const liveClippingOn = useFeatureFlag("live_clipping", Boolean(session?.user?.id));
  // A refusal that a part of the video can't fix (a livestream, an unknown length): said plainly.
  const [lengthError, setLengthError] = useState<LengthProblem | null>(null);
  useEffect(() => {
    // A different link or file starts over.
    setRangeOffer(null);
    setSourceRange(null);
    setLinkLimits(null);
    setPickedPart(null);
    setLengthError(null);
    setLiveOffer(null);
    setLiveChoice(null);
  }, [url, file]);
  const uploadLimitBytes = billingSummary?.max_upload_bytes && billingSummary.max_upload_bytes > 0
    ? billingSummary.max_upload_bytes
    : maxVideoUploadBytes();

  // A pasted link is measured once typing stops, so a video over the plan's limit offers a part
  // (or the plan that takes it) and a livestream says so before the rest of the form is set up.
  // Nothing is charged; Generate checks again. Bumping `sourceCheckRun` measures the same link
  // again, e.g. once a new plan is in effect.
  const [sourceCheckRun, setSourceCheckRun] = useState(0);
  const latestWorkflow = useRef(activeWorkflow);
  latestWorkflow.current = activeWorkflow;
  const latestRangeOffer = useRef(rangeOffer);
  latestRangeOffer.current = rangeOffer;
  const latestPlan = useRef("unknown");
  latestPlan.current = billingSummary?.plan ?? "unknown";
  const canCheckSources = Boolean(
    session?.user?.id && billingSummary && !preview?.active
      && (!billingSummary.monetization_enabled || billingSummary.can_create_task),
  );
  useEffect(() => {
    if (file || !canCheckSources) return;
    const link = url.trim();
    // Without live clipping a channel page can only be refused: say where its recordings are.
    const channelVideos = liveClippingOn ? null : liveChannelVideosUrl(link);
    if (channelVideos) {
      lengthDetectedOn.current = "paste";
      setLengthError({ kind: "live", platform: channelVideos.includes("kick.com") ? "Kick" : "Twitch", upcoming: false, videosUrl: channelVideos });
      return;
    }
    if (!checkableLink(link, { live: liveClippingOn })) return;
    // The flag can arrive after the paste: drop the refusal shown before it did.
    if (liveClippingOn && isLiveOnlyLink(link)) setLengthError(null);
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void fetchSourceCheck(link, controller.signal).then((result) => {
        if (controller.signal.aborted || !result) return;
        if (!result.ok) {
          // Live: the live panel (Creator) or the offer to clip it live, before Generate.
          const live = liveOfferFromError(result.info);
          if (live) {
            setLiveOffer(live);
            setLiveChoice((current) => (live.canClipLive && current ? current : defaultLiveChoice(live)));
            trackEvent("live_stream_detected", { platform: live.platform, can_clip_live: live.canClipLive, plan: latestPlan.current });
            return;
          }
          const problem = lengthProblemForError(result.info);
          if (problem) {
            lengthDetectedOn.current = "paste";
            setLengthError(problem);
          }
          return;
        }
        const offer = rangeOfferForCheck(result.check);
        if (!offer) {
          // The plan takes it whole (maybe only since an upgrade): picking a part is optional.
          setRangeOffer(null);
          setSourceRange(null);
          setLengthError(null);
          setLinkLimits(partLimitsForCheck(result.check));
          return;
        }
        // Generate already got the same answer and the picker is open: leave the user's part alone.
        if (latestRangeOffer.current) return;
        lengthDetectedOn.current = "paste";
        if (latestWorkflow.current === "highlights") offerRange(offer);
        else setLengthError({ kind: "tooLongNoRange", minutes: Math.round(offer.maxSeconds / 60) });
      });
    }, SOURCE_CHECK_DELAY_MS);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [url, file, canCheckSources, sourceCheckRun, offerRange, liveClippingOn]);

  // A file over the limit is measured in the browser, which can't know whether it can be clipped whole in
  // parts: ask, before anything is uploaded. Without an answer the panel offers a part, as always.
  const uploadOverLimit = file && canCheckSources && rangeOffer && !rangeOffer.partsOffer ? rangeOffer.durationSeconds : null;
  useEffect(() => {
    if (uploadOverLimit === null) return;
    const controller = new AbortController();
    void fetchUploadCheck(uploadOverLimit, controller.signal).then((result) => {
      if (controller.signal.aborted || !result?.ok) return;
      const partsOffer = rangeOfferForCheck(result.check)?.partsOffer;
      if (partsOffer) setRangeOffer((current) => (current ? { ...current, partsOffer } : current));
    });
    return () => controller.abort();
  }, [file, uploadOverLimit]);

  // Back from checkout (`/?resume=generation`): put the link that sent them there back in the form.
  const queryClient = useQueryClient();
  const [resumed, setResumed] = useState<{ pending: PendingGeneration; outcome: CheckoutOutcome | null } | null>(null);
  const resumeParam = searchParams.get("resume");
  useEffect(() => {
    if (resumeParam !== "generation") return;
    const outcome = checkoutOutcome(searchParams);
    const pending = readPendingGeneration();
    clearPendingGeneration();
    router.replace("/", { scroll: false });
    if (!pending) return;
    if (pending.url) setUrl(pending.url);
    setResumed({ pending, outcome });
    trackEvent("pending_generation_restored", { outcome: outcome ?? "returned", has_link: Boolean(pending.url), live: pending.live });
    // Once, when the address carries it; the replace above removes it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resumeParam]);
  const upgradedBack = resumed !== null && (resumed.outcome === "success" || resumed.outcome === "upgraded");
  const resumeReady = upgradedBack && planCoversPending(resumed.pending, billingSummary);
  const planChangePoll = useAwaitPlanChange(
    upgradedBack && billingSummary !== null && !resumeReady,
    (summary) => (resumed ? planCoversPending(resumed.pending, summary) : false),
  );
  useEffect(() => {
    const polled = planChangePoll.data;
    if (!resumed || !polled || !planCoversPending(resumed.pending, polled)) return;
    // Everything showing the plan picks it up, and the link is measured against it.
    queryClient.setQueryData(billingSummaryKey, polled);
  }, [planChangePoll.data, resumed, queryClient]);
  const wasReady = useRef(false);
  useEffect(() => {
    if (resumeReady && !wasReady.current) setSourceCheckRun((run) => run + 1);
    wasReady.current = resumeReady;
  }, [resumeReady]);
  const resumeState: "waiting" | "ready" | "pending" | null = !upgradedBack
    ? null
    : resumeReady ? "ready" : planChangePoll.exhausted ? "pending" : "waiting";

  // Product funnel: once per distinct link or file. The key stays in this tab; only the kind is sent.
  const enteredSource = useRef<string | null>(null);
  useEffect(() => {
    const sourceKind = file ? "upload" : urlSource;
    if (!sourceKind) return;
    const key = file ? `upload:${file.name}:${file.size}` : url.trim();
    if (key === enteredSource.current) return;
    enteredSource.current = key;
    trackEvent("source_entered", { source_kind: sourceKind });
  }, [file, url, urlSource]);

  // Agent's onboarding looks at a pasted link (title, length, how many clips) once typing stops.
  useEffect(() => {
    if (file || !urlSource) return;
    const link = url.trim();
    const timer = window.setTimeout(() => emitPebble("pebble:source", { url: link }), 600);
    return () => window.clearTimeout(timer);
  }, [file, url, urlSource]);

  useEffect(() => {
    let cancelled = false;
    clipLengthEdited.current = false;
    setClipLength("auto");
    setSettingsLoaded(false);
    if (session?.user?.id) {
      setIsClipLengthLoading(true);
      void fetch("/api/preferences")
        .then((response) => response.ok ? response.json() : null)
        .then((preferences) => {
          if (cancelled) return;
          if (!clipLengthEdited.current && isClipLength(preferences?.clipLength)) {
            setClipLength(preferences.clipLength);
          }
          // Caption defaults from Settings; anything picked here meanwhile wins.
          const saved = parseCreateSettings(preferences?.createSettings);
          const captionDefaults = { ...savedCaptionDefaults(preferences), ...saved.preset?.font };
          setFontFamily((current) => current ?? captionDefaults.fontFamily);
          setFontSize((current) => current ?? captionDefaults.fontSize);
          setFontColor((current) => current ?? captionDefaults.fontColor);
          if (preferences) applyCreateSettings(saved);
        })
        .catch(() => {})
        .finally(() => { if (!cancelled) setIsClipLengthLoading(false); });
    } else {
      setIsClipLengthLoading(false);
    }
    return () => { cancelled = true; };
  }, [session?.user?.id]);

  // Saved settings fill in whatever the user hasn't already changed while they loaded.
  function applyCreateSettings(saved: CreateSettings) {
    const unlessChanged = <T,>(setter: React.Dispatch<React.SetStateAction<T>>, untouched: T, value: T | undefined) => {
      if (value !== undefined) setter((current) => (Object.is(current, untouched) ? value : current));
    };
    unlessChanged(setWorkflow, initialWorkflow.current, saved.workflow);
    unlessChanged(setCaptionTemplate, "default", saved.captionTemplate);
    unlessChanged(setAddSubtitles, true, saved.addSubtitles);
    unlessChanged<OutputFormat>(setOutputFormat, "vertical", saved.outputFormat);
    unlessChanged(setIncludeBroll, false, saved.includeBroll);
    unlessChanged(setCutLongPauses, true, saved.cutLongPauses);
    unlessChanged(setPauseThresholdMs, "1200", saved.pauseThresholdMs === undefined ? undefined : String(saved.pauseThresholdMs));
    unlessChanged(setRemoveFillerWords, true, saved.removeFillerWords);
    unlessChanged(setFilteredWords, "", saved.filteredWords);
    unlessChanged<EditStyle>(setEditStyle, DEFAULT_EDIT_STYLE, saved.editStyle && { ...DEFAULT_EDIT_STYLE, ...saved.editStyle });
    unlessChanged<LogoPlacement | null>(setLogo, null, saved.logo);
    unlessChanged<CreateSettings["preset"] | null>(setPresetRef, null, saved.preset);
    if (saved.lengths) setWorkflowLengths((current) => ({ ...saved.lengths, ...current }));
    if (saved.advanced) setAdvancedByWorkflow((current) => ({ ...saved.advanced, ...current }));
    setSettingsLoaded(true);
  }

  function resetCreateSettings() {
    chooseClipLength("auto");
    setFontFamily(null);
    setFontSize(null);
    setFontColor(null);
    setCaptionTemplate("default");
    setAddSubtitles(true);
    setOutputFormat("vertical");
    setIncludeBroll(false);
    setCutLongPauses(true);
    setPauseThresholdMs("1200");
    setRemoveFillerWords(true);
    setFilteredWords("");
    setEditStyle(DEFAULT_EDIT_STYLE);
    setWorkflowLengths({});
    setAdvancedByWorkflow({});
    setLogo(null);
    setPresetRef(null);
  }

  const look: PresetLook = {
    clipLength, captionTemplate, addSubtitles, fontFamily, fontSize, fontColor, outputFormat, includeBroll,
    cutLongPauses, pauseThresholdMs, removeFillerWords, filteredWords, editStyle, logo,
  };
  const presetsQuery = useQuery({ queryKey: presetKeys.all, queryFn: fetchPresets, enabled: Boolean(session?.user?.id) });
  const presets = presetsQuery.data;
  const selectedPreset = presets?.find((preset) => preset.id === presetRef?.id) ?? null;

  /** Show a preset in the form. Leaving presets keeps the settings but takes off what the form doesn't show: the show's logo
   *  and the captions and title learned from clips. */
  function selectPreset(preset: ClipPreset | null, keepLook = false) {
    setPresetRef(preset ? { id: preset.id, version: preset.updated_at } : null);
    if (!preset) setEditStyle((style) => ({ ...style, look: undefined }));
    if (keepLook) return;
    if (!preset) { setLogo(null); return; }
    const next = lookFromPreset(preset);
    if (next.clipLength !== clipLength) chooseClipLength(next.clipLength);
    setCaptionTemplate(next.captionTemplate);
    setAddSubtitles(next.addSubtitles);
    setFontFamily(next.fontFamily);
    setFontSize(next.fontSize);
    setFontColor(next.fontColor);
    setOutputFormat(next.outputFormat);
    setIncludeBroll(next.includeBroll);
    setCutLongPauses(next.cutLongPauses);
    setPauseThresholdMs(next.pauseThresholdMs);
    setRemoveFillerWords(next.removeFillerWords);
    setFilteredWords(next.filteredWords);
    setEditStyle(next.editStyle);
    setLogo(next.logo);
  }
  // Remembered settings can name a preset that was changed since, or one of another workspace.
  useEffect(() => {
    if (!settingsLoaded || !presets || !presetRef || presetsQuery.isFetching) return;
    const current = presets.find((preset) => preset.id === presetRef.id);
    if (!current) selectPreset(null);
    else if (current.updated_at !== presetRef.version) selectPreset(current);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- selectPreset only sets state
  }, [settingsLoaded, presets, presetRef, presetsQuery.isFetching]);
  // Likewise a remembered logo: one this workspace doesn't have can't be used here.
  const checkedLogo = useRef(false);
  useEffect(() => {
    if (!settingsLoaded || checkedLogo.current) return;
    checkedLogo.current = true;
    if (!logo) return;
    const { id } = logo;
    void fetch(logoUrl(id)).then((response) => {
      if (response.status === 404) setLogo((current) => (current?.id === id ? null : current));
    }).catch(() => {});
  }, [settingsLoaded, logo]);

  function chooseClipLength(value: ClipLength) {
    clipLengthEdited.current = true;
    setClipLength(value);
    setIsClipLengthLoading(false);
    setClipLengthSaveError(false);
    // Serialize changes so a slow previous save cannot overwrite the latest choice.
    clipLengthSave.current = clipLengthSave.current.then(async () => {
      try {
        const response = await fetch("/api/preferences", {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ clipLength: value }),
        });
        setClipLengthSaveError(!response.ok);
      } catch {
        setClipLengthSaveError(true);
      }
    });
  }

  const fontsQuery = useQuery({ queryKey: createOptionKeys.fonts, queryFn: fetchFonts });
  const availableFonts = fontsQuery.data ?? NO_FONTS;
  const fontLoadError = fontsQuery.isError && !fontsQuery.isFetching ? t("errors.fonts") : null;
  useEffect(() => {
    if (fontsQuery.error) console.error("Failed to load fonts:", fontsQuery.error);
  }, [fontsQuery.error]);
  useEffect(() => {
    if (!fontsQuery.data) return;
    const styleElement = document.createElement("style");
    styleElement.id = "custom-fonts";
    styleElement.innerHTML = fontsQuery.data.map((font) => `
        @font-face {
          font-family: '${font.name}';
          src: url('/api/fonts/${font.name}') format('${font.format === "otf" ? "opentype" : "truetype"}');
          font-weight: normal;
          font-style: normal;
        }`).join("\n");
    document.getElementById("custom-fonts")?.remove();
    document.head.appendChild(styleElement);
  }, [fontsQuery.data]);

  // Animated templates are asked for only once dynamic edits are on, so nobody else ever sees their ids.
  const templatesQuery = useQuery({
    queryKey: createOptionKeys.captionTemplates(fxEnabled),
    queryFn: () => fetchCaptionTemplates(fxEnabled),
    // The standard list stays up while the one with animated templates loads.
    placeholderData: keepPreviousData,
  });
  const availableTemplates = templatesQuery.data ?? NO_TEMPLATES;
  useEffect(() => {
    if (templatesQuery.error) console.error("Failed to load caption templates:", templatesQuery.error);
  }, [templatesQuery.error]);

  // B-roll is only offered when the server has a stock footage provider.
  const { data: brollProvider } = useQuery({
    queryKey: createOptionKeys.brollStatus,
    queryFn: fetchBrollProvider,
  });

  const attachFile = (next: File | null) => {
    if (next && !next.type.startsWith("video/") && !/\.(mp4|mov|avi|mkv|webm|m4v)$/i.test(next.name)) {
      setError(t("errors.notVideo"));
      return;
    }
    if (next && next.size > uploadLimitBytes) {
      setError(t("errors.fileTooLarge", {
        size: formatBytes(next.size),
        limit: formatUploadLimit(uploadLimitBytes),
      }));
      if (fileInputRef.current) fileInputRef.current.value = "";
      return;
    }
    setError(null);
    setFile(next);
    // The length is only used for a hint, so it is read in the background.
    durationFile.current = next;
    setSourceSeconds(null);
    if (next) {
      void readVideoDuration(next).then((seconds) => {
        if (durationFile.current !== next) return;
        setSourceSeconds(seconds);
        if (seconds) emitPebble("pebble:file", { durationSeconds: seconds });
      });
    }
    if (!next && fileInputRef.current) fileInputRef.current.value = "";
    if (!next) requestAnimationFrame(() => urlInputRef.current?.focus());
  };

  // The tour shows each workflow on the real page, then puts back what was selected.
  const workflowBeforeTour = useRef<Workflow | null>(null);
  const previewWorkflow = useCallback((next: Workflow) => {
    setWorkflow((current) => {
      workflowBeforeTour.current ??= current;
      return next;
    });
  }, []);
  const endWorkflowPreview = useCallback(() => {
    if (workflowBeforeTour.current) setWorkflow(workflowBeforeTour.current);
    workflowBeforeTour.current = null;
  }, []);
  // A tour step about something inside the settings menu opens it on that section (idempotent: an open menu stays
  // open). The menu is the composer's own popover, driven through its trigger and tabs.
  const settingsOpenedByTour = useRef(false);
  const presetsOpenedByTour = useRef(false);
  const openSettingsSection = useCallback((id: string) => {
    if (id === "presets") {
      presetsOpenedByTour.current = true;
      setPresetsOpen(true);
      return;
    }
    const trigger = document.querySelector<HTMLElement>('[data-tour="composer-settings"]');
    if (!trigger) return;
    // The popover's rows mount a frame or two after the trigger opens it: keep looking briefly.
    const select = (attempts: number) => {
      const row = document.getElementById(`composer-settings-row-${id}`);
      if (!row) {
        if (attempts > 0) requestAnimationFrame(() => select(attempts - 1));
        return;
      }
      if (row.getAttribute("aria-expanded") !== "true") row.click();
    };
    if (trigger.getAttribute("aria-expanded") === "true") {
      select(20);
      return;
    }
    settingsOpenedByTour.current = true;
    trigger.click();
    requestAnimationFrame(() => select(20));
  }, []);
  const endTour = useCallback(() => {
    endWorkflowPreview();
    const trigger = document.querySelector<HTMLElement>('[data-tour="composer-settings"]');
    if (settingsOpenedByTour.current && trigger?.getAttribute("aria-expanded") === "true") trigger.click();
    settingsOpenedByTour.current = false;
    if (presetsOpenedByTour.current) setPresetsOpen(false);
    presetsOpenedByTour.current = false;
  }, [endWorkflowPreview]);

  const chooseWorkflow = (next: Workflow) => {
    setWorkflow(next);
    setShowTopicIssue(false);
    setError(null);
    setSuggestion((current) => (current?.workflow === next ? null : current));
  };

  /** The workflow a request reads like, when it differs from what is picked and the user may choose it. */
  const suggestionFor = (text: string): WorkflowIntent | null => {
    const intent = detectWorkflowIntent(text);
    if (!intent.workflow || !offeredWorkflows.has(intent.workflow)) return null;
    if (intent.workflow !== activeWorkflow) return intent;
    if (intent.workflow === "series" && intent.partCount && intent.partCount !== partCount) return intent;
    if (intent.workflow === "topic" && intent.topic && normalizeTopic(intent.topic) !== normalizeTopic(topic)) return intent;
    return null;
  };

  /**
   * Pulls a request out of the link box: "link + words" keeps the link and moves
   * the words to instructions; words alone get a prompt instead of a red error.
   * Returns what to submit, or null when the user should look first.
   */
  const rescueSource = (
    value: string,
    base: { instructions: string; open: boolean } = { instructions, open: instructionsOpen },
  ): { url: string; instructions: string } | null => {
    const unchanged = { url: value, instructions: base.instructions };
    if (!instructionsOffered || !value.trim() || value === keptAsTyped.current) return unchanged;
    const { url: link, rest } = splitSourceAndInstructions(value);
    if (link && rest) {
      const nextInstructions = appendInstruction(base.instructions, rest);
      const intent = suggestionFor(rest);
      setUrl(link);
      setInstructions(nextInstructions);
      setInstructionsOpen(true);
      setRescue({ kind: "moved", text: rest, undo: { url: value, instructions: base.instructions, open: base.open } });
      setSuggestion(intent);
      if (!intent) return { url: link, instructions: nextInstructions };
      heldAt.current = performance.now();
      return null;
    }
    if (!link && looksLikeInstruction(value)) {
      setRescue({ kind: "notALink", text: value.trim() });
      setSuggestion(suggestionFor(value));
      heldAt.current = performance.now();
      return null;
    }
    if (link && link !== value.trim()) {
      // Only punctuation around the link ("(https://youtu.be/…),"): keep the link.
      setUrl(link);
      return { url: link, instructions: base.instructions };
    }
    return unchanged;
  };

  /**
   * Edits to the link box. The "not a link" note promises to keep the request,
   * so a link that replaces it moves the request to instructions.
   */
  const changeUrl = (value: string) => {
    setUrl(value);
    heldAt.current = 0;
    let base = { instructions, open: instructionsOpen };
    if (rescue?.kind === "notALink" && !value.includes(rescue.text)) {
      if (splitSourceAndInstructions(value).url) {
        base = { instructions: appendInstruction(instructions, rescue.text), open: true };
        setInstructions(base.instructions);
        setInstructionsOpen(true);
        setRescue({ kind: "moved", text: rescue.text, undo: { url: null, instructions, open: instructionsOpen } });
      } else if (value.trim() && !isLinkInProgress(value)) {
        // A different request: the next blur reads it again.
        setRescue(null);
        setSuggestion(null);
      }
    }
    if (pastedIntoUrl.current) {
      pastedIntoUrl.current = false;
      rescueSource(value, base);
    }
  };

  const moveToInstructions = () => {
    if (rescue?.kind !== "notALink") return;
    heldAt.current = 0;
    setRescue({ kind: "moved", text: rescue.text, undo: { url, instructions, open: instructionsOpen } });
    setInstructions(appendInstruction(instructions, rescue.text));
    setInstructionsOpen(true);
    setUrl("");
    requestAnimationFrame(() => urlInputRef.current?.focus());
  };

  const undoRescue = () => {
    if (rescue?.kind !== "moved") return;
    heldAt.current = 0;
    if (rescue.undo.url !== null) {
      keptAsTyped.current = rescue.undo.url;
      setUrl(rescue.undo.url);
    }
    setInstructions(rescue.undo.instructions);
    setInstructionsOpen(rescue.undo.open);
    setRescue(null);
    setSuggestion(null);
  };

  const applySuggestion = (intent: WorkflowIntent) => {
    if (!intent.workflow) return;
    heldAt.current = 0;
    chooseWorkflow(intent.workflow);
    if (intent.partCount) setPartCount(intent.partCount);
    if (intent.topic) setTopic(intent.topic);
    setSuggestion(null);
    if (intent.workflow === "topic" && !intent.topic) requestAnimationFrame(() => topicInputRef.current?.focus());
  };

  const openInstructions = () => {
    setInstructionsOpen(true);
    requestAnimationFrame(() => instructionsRef.current?.focus());
  };

  const workflowErrorMessage = (info: ApiErrorInfo): string | null => {
    const code = info.code;
    if (!code || !Object.hasOwn(WORKFLOW_ERROR_CODES, code)) return null;
    if (code === "TOO_MANY_PARTS") {
      const maxParts = info.detail?.max_parts;
      return typeof maxParts === "number" ? t("workflowErrors.TOO_MANY_PARTS", { max_parts: maxParts }) : null;
    }
    return t(`workflowErrors.${code}`);
  };

  const handleFontUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const fontFile = event.target.files?.[0];
    event.target.value = "";
    if (!fontFile) return;

    const lower = fontFile.name.toLowerCase();
    if (!lower.endsWith(".ttf") && !lower.endsWith(".otf")) {
      setError(t("errors.fontType"));
      return;
    }

    try {
      setIsUploadingFont(true);
      setError(null);
      const formData = new FormData();
      formData.append("file", fontFile);
      const response = await fetch("/api/fonts/upload", { method: "POST", body: formData });
      if (!response.ok) {
        setError(formatSupportMessage(await parseApiError(response, t("errors.uploadFont"))));
        return;
      }
      const data = await response.json();
      if (data?.font?.name) byHand(setFontFamily)(data.font.name);
      await queryClient.invalidateQueries({ queryKey: createOptionKeys.fonts });
    } catch (uploadError) {
      console.error("Failed to upload font:", uploadError);
      setError(t("errors.uploadFontRetry"));
    } finally {
      setIsUploadingFont(false);
    }
  };

  const filteredFonts = availableFonts.filter((font) => {
    const keyword = fontSearch.toLowerCase().trim();
    return !keyword || font.display_name.toLowerCase().includes(keyword) || font.name.toLowerCase().includes(keyword);
  });

  const canUploadCustomFonts =
    !billingSummary?.monetization_enabled ||
    hasPaidAccess(billingSummary.plan, billingSummary.subscription_status, billingSummary.subscription_provider);

  // Effective values for the live preview only — the submitted payload keeps nulls.
  // A stored animated template while dynamic edits are off shows (and sends) its legacy fallback; the choice is kept.
  const shownTemplate = sendableCaptionTemplate(captionTemplate, fxEnabled);
  const legacyTemplates = availableTemplates.filter((template) => !template.fx && !isFxTemplate(template.id));
  const fxOffered = new Set(offeredFxTemplates(editStylesInfo));
  const fxTemplateOptions: CaptionStyleOption[] = availableTemplates.flatMap((template) =>
    isFxTemplate(template.id) && fxOffered.has(template.id) ? [{ id: template.id, name: template.name, description: template.description }] : []);
  const fxTemplateSelected = fxEnabled && isFxTemplate(shownTemplate);
  // One list: the classic styles from their own font and colours, then the animated ones drawn live.
  const captionOptions: CaptionStyleOption[] = [
    ...(legacyTemplates.length ? legacyTemplates : [{ id: "default", name: t("defaultTemplate"), description: t("defaultTemplateDescription"), animation: "" } as CaptionTemplate]).map((template) => ({
      id: template.id, name: template.name, description: template.description,
      classic: {
        font: template.font_family ?? "THEBOLDFONT", size: template.font_size ?? 32,
        color: template.font_color ?? "#FFFFFF", highlight: template.highlight_color ?? "#FFE000",
      },
    })),
    ...(fxEnabled ? fxTemplateOptions : []),
  ];
  const selectedTemplate = availableTemplates.find((template) => template.id === shownTemplate);
  const previewFontFamily = fontFamily ?? selectedTemplate?.font_family ?? "TikTokSans-Regular";
  const previewFontSize = fontSize ?? selectedTemplate?.font_size ?? 24;
  const previewFontColor = fontColor ?? selectedTemplate?.font_color ?? "#FFFFFF";
  const generationRequiresUpgrade = Boolean(billingSummary?.monetization_enabled && !billingSummary.can_create_task);
  const upgradeState = billingSummary?.monetization_enabled ? getUpgradeState(billingSummary) : null;
  const billingTeamId = billingSummary?.workspace_type === "team" ? billingSummary.team_id : null;
  const teamRole = useTeamRole(billingTeamId);
  // Users can explore every option; the plan prompt only appears when they hit Generate.
  const controlsDisabled = isLoading;
  const hasSource = sourceType === "upload" ? Boolean(file) : Boolean(url.trim());
  const cleanupCount = [cutLongPauses, removeFillerWords, filteredWords.trim().length > 0].filter(Boolean).length;
  const customized = fontFamily !== null || fontSize !== null || fontColor !== null;
  // Series, recap and trailer lengths are per generation; only the clip length is saved.
  const lengthLoading = !usesWorkflowLength && isClipLengthLoading;
  const selectedLength = usesWorkflowLength ? workflowLength : clipLength;
  const lengthText = (key: "picker" | "title" | "hint" | ClipLength) =>
    usesWorkflowLength ? t(`lengthByWorkflow.${lengthWorkflow}.${key === "title" ? "picker" : key}`) : t(`clipLength.${key}`);
  const topicProblem = activeWorkflow === "topic" ? topicIssue(topic) : null;
  const instructionsUsed = instructionsOffered ? instructions.trim().length : 0;
  const instructionsTooLong = instructionsUsed > INSTRUCTIONS_MAX_CHARS;
  const workflowInfo = workflowsInfo?.workflows.find((entry) => entry.id === activeWorkflow);
  const minSourceSeconds = workflowInfo?.min_source_seconds ?? MIN_SOURCE_SECONDS[activeWorkflow];
  const uploadMaxSeconds = billingSummary?.max_upload_duration_seconds ?? null;
  useEffect(() => {
    if (sourceType !== "upload" || sourceSeconds === null || !uploadMaxSeconds || sourceSeconds <= uploadMaxSeconds) return;
    if (rangeOffer) return;
    offerRange({ durationSeconds: sourceSeconds, maxSeconds: uploadMaxSeconds, minSeconds: DEFAULT_MIN_RANGE_SECONDS });
  }, [sourceType, sourceSeconds, uploadMaxSeconds, rangeOffer, offerRange]);
  // Parts work with highlights only, and a free preview is always the whole video (`canCheckSources`).
  const partLimits = activeWorkflow === "highlights" && canCheckSources && !rangeOffer && !liveOffer
    ? file ? fittingSourceLimits(sourceSeconds, uploadMaxSeconds) : linkLimits
    : null;
  // A whole video in parts is plain highlights: the server refuses a workflow or instructions with it.
  const wholeOffer = activeWorkflow === "highlights" && instructionsUsed === 0 ? rangeOffer?.partsOffer : undefined;
  const chosenLimits = rangeOffer ?? partLimits;
  const chosenRange = rangeOffer ? sourceRange : partLimits ? pickedPart : null;
  const rangeProblem = chosenLimits && chosenRange ? sourceRangeProblem(chosenRange, chosenLimits) : null;
  // The next plan's per-video cap as the server states it; the build-time copy only when it doesn't say.
  const nextPlanMaxSeconds = upgradeState?.nextPlan
    ? billingSummary?.plan_max_duration_seconds?.[upgradeState.nextPlan.id as "pro" | "scale"] ?? upgradeState.nextPlan.youtubeMaxMinutes * 60
    : null;
  // A team workspace's limits come from the team, so it never gets a personal plan offer.
  const tooLongUpgradePlan = rangeOffer && !billingTeamId && upgradeState?.nextPlan && nextPlanMaxSeconds !== null && nextPlanMaxSeconds > rangeOffer.maxSeconds
    ? upgradeState.nextPlan
    : null;
  // Clipping live is Creator's: straight to checkout from the live panel, coming back to this link.
  // App Store subscribers and team workspaces get the plans dialog instead.
  const creatorName = tCommon(`plans.${billingPlanMessageKey("scale")}`);
  const liveUpgrade: LiveUpgrade | null = liveOffer && !liveOffer.canClipLive && billingSummary?.monetization_enabled
    && !billingTeamId && !upgradeState?.managedByAppStore && !upgradeState?.needsPayment && billingSummary.plan !== "scale"
    ? {
        plan: "scale",
        planName: creatorName,
        showProratedPrice: Boolean(upgradeState?.isPaid && billingSummary.subscription_provider === "stripe"),
        start: async (priceShown) => {
          trackEvent("live_upgrade_clicked", { platform: liveOffer.platform, plan: billingSummary.plan ?? "unknown", price_shown: priceShown });
          savePendingGeneration({ url: url.trim(), fileName: null, durationSeconds: null, live: true, plan: "scale" });
          try {
            await startUpgrade("scale", "live_stream", billingSummary.billing_interval ?? "month", RESUME_RETURN_PATH);
          } catch (upgradeError) {
            clearPendingGeneration();
            throw upgradeError;
          }
        },
      }
    : null;
  // The parts offer for a file arrives after the refusal itself: still one refusal.
  const overLimitKey = rangeOffer ? `${rangeOffer.durationSeconds}/${rangeOffer.maxSeconds}` : null;
  const analyticsSourceKind = () => (file ? "upload" as const : validateVideoSourceUrl(url).source ?? "unknown");
  useEffect(() => {
    // A video whose length can't be read wasn't refused for being too long.
    if (!rangeOffer && lengthError?.kind !== "tooLongNoRange") return;
    trackEvent("video_too_long_shown", {
      source_kind: analyticsSourceKind(),
      plan: billingSummary?.plan ?? "unknown",
      duration_minutes: rangeOffer ? Math.round(rangeOffer.durationSeconds / 60) : 0,
      max_minutes: rangeOffer ? Math.round(rangeOffer.maxSeconds / 60) : lengthError?.kind === "tooLongNoRange" ? lengthError.minutes : 0,
      range_offered: Boolean(rangeOffer),
      upgrade_offered: Boolean(tooLongUpgradePlan),
      detected_on: lengthDetectedOn.current,
    });
    // Once per refusal; the plan and source are read as they were then.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [overLimitKey, lengthError]);
  useEffect(() => {
    if (lengthError?.kind !== "live" && lengthError?.kind !== "processing") return;
    trackEvent("source_not_recording_shown", {
      source_kind: analyticsSourceKind(),
      state: lengthError.kind === "processing" ? "processing" : lengthError.videosUrl ? "channel" : lengthError.upcoming ? "upcoming" : "live",
      detected_on: lengthDetectedOn.current,
    });
    // Once per refusal.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lengthError]);
  const sourceTooShort = activeWorkflow !== "highlights" && sourceType === "upload" && sourceSeconds !== null && sourceSeconds < minSourceSeconds;
  // An explicit part count needs room for every part at its shortest (backend: D ≥ N · min · 1.25).
  const partRange = workflowsInfo?.workflows.find((entry) => entry.id === "series")?.lengths?.[workflowLengths.series ?? "auto"];
  const maxPartsThatFit = activeWorkflow === "series" && sourceType === "upload" && sourceSeconds !== null && Array.isArray(partRange)
    ? Math.floor(sourceSeconds / (partRange[0] * 1.25))
    : null;
  const partOptions: PartCount[] = typeof partCount === "number" && !(PART_COUNT_OPTIONS as readonly PartCount[]).includes(partCount)
    ? ["auto", ...[...PART_COUNT_OPTIONS.filter((value): value is Exclude<typeof value, "auto"> => value !== "auto"), partCount].sort((a, b) => a - b)]
    : [...PART_COUNT_OPTIONS];
  const partLabel = partCount === "auto" ? t("parts.auto") : String(partCount);
  const fxTemplateName = fxTemplateSelected && t.has(`animatedCaptions.templates.${shownTemplate}.name`) ? t(`animatedCaptions.templates.${shownTemplate}.name`) : null;
  const captionSummary = addSubtitles ? fxTemplateName || selectedTemplate?.name || t("defaultTemplate") : t("noCaptions");
  const editsActive = fxEnabled && editStyle.intensity !== "off";
  const customCount = [fontFamily, fontSize, fontColor].filter((value) => value !== null).length;
  const captionDescription = fxTemplateSelected && t.has(`animatedCaptions.templates.${shownTemplate}.description`)
    ? t(`animatedCaptions.templates.${shownTemplate}.description`)
    : selectedTemplate?.description ?? "";
  const cleanupTuned = (pauseThresholdMs !== "1200" ? 1 : 0) + (filteredWords.trim() ? 1 : 0);
  // B-roll sits with the edits when they are offered, and keeps its own section otherwise.
  const brollInEdits = fxEnabled && editStylesInfo !== null;
  const brollAvailable = Boolean(brollProvider);
  const brollRow = (
    <div className="flex items-center justify-between gap-4">
      <div>
        <label htmlFor="include-broll" className="text-sm font-medium">{t("broll")}</label>
        <p className="text-xs text-muted-foreground">{t("brollHint", { provider: brollProvider ?? "" })}</p>
      </div>
      <Switch id="include-broll" checked={includeBroll} onCheckedChange={setIncludeBroll} disabled={controlsDisabled} />
    </div>
  );
  // Saved edits wait for the server's answer, like a saved workflow: sending them early would drop them.
  const awaitingEditStyles = editStylesInfo === null && (editStyle.intensity !== "off" || isFxTemplate(captionTemplate));
  // Next to the length, only what differs from the usual.
  const lengthSummary = selectedLength === "auto" ? t("clipLength.auto") : lengthText(selectedLength);
  const settingsSummary = [
    ...(activeWorkflow === "series" && partCount !== "auto" ? [t("parts.picker", { value: partLabel })] : []),
    ...(addSubtitles && shownTemplate === "default" ? [] : [captionSummary]),
    ...(outputFormat === "vertical" ? [] : [t(`framingOptions.${outputFormat}.label`)]),
    ...(editsActive ? [`${t("edits.section")}: ${t(`edits.intensity.${editStyle.intensity}.label`)}`] : []),
    ...(logo?.enabled && !selectedPreset ? [t("logo.title")] : []),
  ].join(" · ");

  // Only what is valid is remembered, so a half-typed number never comes back to block the form.
  const rememberedEdits = editStylePreference(pickedEdits);
  const settingsToSave = JSON.stringify({
    createSettings: {
      workflow,
      captionTemplate,
      addSubtitles,
      outputFormat,
      includeBroll,
      cutLongPauses,
      removeFillerWords,
      filteredWords,
      lengths: workflowLengths,
      advanced: Object.fromEntries(Object.entries(advancedByWorkflow).map(([id, values]) => {
        const schema = workflowsInfo?.workflows.find((entry) => entry.id === id)?.settings;
        return [id, schema?.length ? changedSettings(schema, values) : values];
      })),
      // Kept while the feature is off for this account, so it comes back when the flag does.
      ...(Object.keys(rememberedEdits).length ? { editStyle: rememberedEdits } : {}),
      ...(logo ? { logo } : {}),
      // The defaults below can't hold a preset's white or its big letters.
      ...(presetRef ? { preset: { ...presetRef, font: { fontSize, fontColor } } } : {}),
      ...(Number.isInteger(Number(pauseThresholdMs)) && Number(pauseThresholdMs) >= 250 && Number(pauseThresholdMs) <= 3000 ? { pauseThresholdMs: Number(pauseThresholdMs) } : {}),
    },
    // Back to the template's own look is stored as the stock defaults, which read back as "not customized".
    fontFamily: fontFamily ?? STOCK_FONT_DEFAULTS.fontFamily,
    ...(fontSize === null || (fontSize >= 12 && fontSize <= 48) ? { fontSize: fontSize ?? STOCK_FONT_DEFAULTS.fontSize } : {}),
    fontColor: /^#[0-9A-Fa-f]{6}$/.test(fontColor ?? "") ? fontColor : STOCK_FONT_DEFAULTS.fontColor,
  });
  // A setting's allowed range can change after it was saved: drop what no longer fits instead of blocking the form.
  useEffect(() => {
    if (!settingsLoaded || !workflowsInfo) return;
    setAdvancedByWorkflow((current) => Object.fromEntries(Object.entries(current).map(([id, values]) => {
      const schema = workflowsInfo.workflows.find((entry) => entry.id === id)?.settings;
      return [id, schema?.length ? changedSettings(schema, values) : values];
    })));
  }, [settingsLoaded, workflowsInfo]);
  const savedSettings = useRef<string | null>(null);
  const pendingSettings = useRef<string | null>(null);
  const saveSettings = useRef((body: string, keepalive = false) => {
    savedSettings.current = body;
    pendingSettings.current = null;
    void fetch("/api/preferences", { method: "PATCH", headers: { "Content-Type": "application/json" }, body, keepalive }).catch(() => {});
  });
  useEffect(() => {
    if (!settingsLoaded) {
      savedSettings.current = null;
      return;
    }
    // The first look after loading is what's already stored.
    if (savedSettings.current === null) {
      savedSettings.current = settingsToSave;
      return;
    }
    if (savedSettings.current === settingsToSave) {
      pendingSettings.current = null;
      return;
    }
    pendingSettings.current = settingsToSave;
    const timer = setTimeout(() => saveSettings.current(settingsToSave), SETTINGS_SAVE_DELAY_MS);
    return () => clearTimeout(timer);
  }, [settingsLoaded, settingsToSave]);
  // Generating navigates away straight after a change: don't lose it.
  useEffect(() => () => {
    if (pendingSettings.current) saveSettings.current(pendingSettings.current, true);
  }, []);
  const partsProblem = activeWorkflow === "series" && typeof partCount === "number" && maxPartsThatFit !== null && partCount > maxPartsThatFit
    ? maxPartsThatFit < 2 ? t("workflowErrors.SOURCE_TOO_SHORT_FOR_SERIES") : t("workflowErrors.TOO_MANY_PARTS", { max_parts: maxPartsThatFit })
    : null;

  /** `whole`: clip the whole over-limit video as a row of parts (Creator), not the picked part. */
  const handleSubmit = async (e?: React.FormEvent, whole = false) => {
    e?.preventDefault();
    if (!hasSource || isLoading || lengthLoading || !session?.user?.id || awaitingWorkflows || awaitingEditStyles) return;
    // Clicking Generate first blurs the link box; if that blur just held a request back, let the user see it.
    if (heldAt.current > 0 && performance.now() - heldAt.current < 800) return;
    const wholeInParts = whole && Boolean(wholeOffer?.allowed);
    if (rangeProblem && !wholeInParts) {
      (rangeOffer ? rangePanelRef : clipPartRef).current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
      return;
    }
    let sourceUrl = url;
    let requestInstructions = instructions;
    if (sourceType !== "upload") {
      const rescued = rescueSource(url);
      if (!rescued) return;
      sourceUrl = rescued.url;
      requestInstructions = rescued.instructions;
    }
    if (topicProblem) {
      setShowTopicIssue(true);
      topicInputRef.current?.focus();
      return;
    }
    const sentInstructions = instructionsOffered ? requestInstructions.trim() : "";
    if (sentInstructions.length > INSTRUCTIONS_MAX_CHARS) {
      setInstructionsOpen(true);
      return;
    }
    // The server would refuse this upload for its length: say so before spending minutes uploading it.
    if (activeWorkflow !== "highlights" && (sourceTooShort || partsProblem)) {
      setError(sourceTooShort ? t(`workflowErrors.${SOURCE_TOO_SHORT_CODES[activeWorkflow]}`) : partsProblem);
      return;
    }
    trackEvent("generate_clicked", {
      workflow: activeWorkflow,
      source_kind: sourceType === "upload" ? "upload" : validateVideoSourceUrl(sourceUrl).source ?? "unknown",
      has_instructions: Boolean(sentInstructions),
      blocked_by_upgrade: generationRequiresUpgrade,
    });
    // The free preview: plain highlights of one linked video, nothing else on top.
    const freePreview = Boolean(preview?.active && generationRequiresUpgrade && activeWorkflow === "highlights" && !sentInstructions);
    if (generationRequiresUpgrade && !freePreview) {
      // A limit a team admin set for this member is not something a plan fixes.
      openUpgrade(memberLimitReason(billingSummary) ?? { kind: upgradeState?.isPaid ? "limit" : "start" });
      return;
    }
    // Every minute of a whole video is needed up front: say what is missing before hours of video are uploaded.
    if (wholeInParts && wholeOffer && sourceType === "upload" && !rangeOffer?.uploadedUrl && billingSummary?.monetization_enabled) {
      const requiredMinutes = wholeOffer.minutes;
      const memberLeft = billingSummary.member_remaining_minutes;
      const left = billingSummary.remaining_minutes;
      const missing = typeof memberLeft === "number" && memberLeft < requiredMinutes
        ? memberLimitReason({ ...billingSummary, member_limit_reached: true }, requiredMinutes)
        : null;
      if (missing || (typeof left === "number" && left < requiredMinutes)) {
        openUpgrade(missing ?? { kind: "limit", requiredMinutes, remainingMinutes: Math.max(0, left ?? 0) });
        return;
      }
    }
    if (sourceType !== "upload") {
      const validation = validateVideoSourceUrl(sourceUrl);
      if (validation.error) { setError(validation.error); return; }
    }

    // Both ends left where they were is the whole video: that request stays exactly as before.
    const requestedPart = !wholeInParts && chosenLimits && chosenRange && !coversWholeSource(chosenRange, chosenLimits) ? chosenRange : null;

    setIsLoading(true);
    setError(null);
    setStatusMessage("");

    const fontOptions = buildFontOptionsPayload(fontFamily, fontSize, fontColor);
    // Sanitised at send time (§15): no edit_style and no animated template unless the flag said enabled === true.
    const fxFields = fxCreateFields({ editStyle, captionTemplate }, editStylesInfo);

    try {
      let videoUrl = sourceUrl.trim();
      const normalizedPauseThreshold = Number.isFinite(Number(pauseThresholdMs))
        ? Math.max(250, Math.min(3000, Math.round(Number(pauseThresholdMs))))
        : 1200;
      const normalizedFilteredWords = filteredWords.split(",").map((word) => word.trim().toLowerCase()).filter(Boolean);

      if (sourceType === "upload" && file) {
        if (rangeOffer?.uploadedUrl) {
          videoUrl = rangeOffer.uploadedUrl;
        } else {
          setStatusMessage(t("status.uploading"));
          videoUrl = await uploadVideoFile(file, uploadLimitBytes);
          // Kept for another try: a video this long takes a while to upload.
          setRangeOffer((current) => (current ? { ...current, uploadedUrl: videoUrl } : current));
        }
      }

      const request: Record<string, unknown> = {
        source: {
          url: videoUrl,
          title: sourceType === "upload" && file?.name ? file.name.slice(0, 500) : null,
          // Only once a part was picked: a whole-video request stays exactly as before.
          ...(wholeInParts ? { parts: "all" } : sourceRangeFields(requestedPart)),
          // Only after the server said the link is live and the person chose what to clip.
          ...liveSourceFields(liveOffer?.canClipLive ? liveChoice : null),
        },
        font_options: fontOptions,
        caption_template: fxFields.caption_template,
        processing_mode: "fast",
        output_format: outputFormat,
        clip_length: selectedLength,
        add_subtitles: addSubtitles,
        include_broll: brollAvailable && includeBroll,
        cut_long_pauses: cutLongPauses,
        pause_threshold_ms: normalizedPauseThreshold,
        remove_filler_words: removeFillerWords,
        filtered_words: normalizedFilteredWords,
        // Only when intensity isn't off: an off request stays exactly today's.
        ...(fxFields.edit_style && !freePreview ? { edit_style: fxFields.edit_style } : {}),
        ...(logo?.enabled ? { logo } : {}),
        ...(freePreview ? { preview: true } : {}),
      };
      // Plain highlights without instructions sends exactly the request it always has.
      const options: WorkflowOptions = {};
      if (activeWorkflow !== "highlights") {
        request.workflow = activeWorkflow;
        if (activeWorkflow === "topic") options.topic = normalizeTopic(topic);
        if (activeWorkflow === "series" && partCount !== "auto") options.part_count = partCount;
      }
      if (advancedCount > 0) options.advanced = advancedChanges;
      if (Object.keys(options).length > 0) request.workflow_options = options;
      if (sentInstructions) request.instructions = sentInstructions;

      setStatusMessage(sourceType === "youtube" ? t("status.checkingLength") : t("status.starting"));
      const startResponse = await fetch("/api/tasks/create", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(request),
      });

      if (!startResponse.ok) {
        const info = await parseApiError(startResponse, t("errors.api", { status: startResponse.status }));
        // A kept upload that failed again may be gone from the server: the next try sends the file again.
        if (videoUrl === rangeOffer?.uploadedUrl && (startResponse.status === 404 || startResponse.status >= 500)) setRangeOffer((current) => (current ? { ...current, uploadedUrl: undefined } : current));
        if (freePreview && (info.code === "VIDEO_TOO_LONG" || info.code === "PREVIEW_UNAVAILABLE")) {
          // Agent explains (in the dock) and offers the plans; the form shows the same line.
          emitPebble("pebble:preview-error", { code: info.code ?? null, message: info.message });
          setError(info.message);
          setIsLoading(false);
          setStatusMessage("");
          return;
        }
        const live = liveOfferFromError(info);
        if (live) {
          setLiveOffer(live);
          setLiveChoice(defaultLiveChoice(live));
          trackEvent("live_stream_detected", { platform: live.platform, can_clip_live: live.canClipLive, plan: billingSummary?.plan ?? "unknown" });
          setIsLoading(false);
          setStatusMessage("");
          requestAnimationFrame(() => livePanelRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }));
          return;
        }
        if (info.code === LIVE_REQUIRES_CREATOR) {
          openUpgrade({ kind: "live" });
          setIsLoading(false);
          setStatusMessage("");
          return;
        }
        const lengthProblem = lengthProblemForError(info);
        if (lengthProblem) {
          lengthDetectedOn.current = "generate";
          setLengthError(lengthProblem);
          setIsLoading(false);
          setStatusMessage("");
          return;
        }
        const tooLong = tooLongRangeOffer(info);
        if (!tooLong && info.code === "VIDEO_TOO_LONG" && (info.detail as Record<string, unknown> | undefined)?.range_allowed === false) {
          lengthDetectedOn.current = "generate";
          setLengthError({ kind: "tooLongNoRange", minutes: Math.round(Number((info.detail as Record<string, unknown>).max_duration_seconds) / 60) || 0 });
          setIsLoading(false);
          setStatusMessage("");
          return;
        }
        if (tooLong) {
          lengthDetectedOn.current = "generate";
          offerRange({ ...tooLong, ...(sourceType === "upload" ? { uploadedUrl: videoUrl } : {}) });
          setIsLoading(false);
          setStatusMessage("");
          return;
        }
        const upgradeForError = upgradeReasonForError(info.code, info.detail, nextPlanMaxSeconds !== null ? nextPlanMaxSeconds / 60 : undefined);
        if (upgradeForError) {
          openUpgrade(upgradeForError);
          setIsLoading(false);
          setStatusMessage("");
          return;
        }
        throw new Error(formatSupportMessage({ ...info, message: workflowErrorMessage(info) ?? info.message }));
      }

      const startResult = await startResponse.json();
      const alreadyProcessing = Boolean(startResult.duplicate) || startResult.code === "DUPLICATE_SOURCE"
        || Boolean(startResult.already_following) || Boolean(startResult.already_clipping);
      if (liveOffer && liveChoice && !alreadyProcessing) trackEvent("live_clip_started", {
        platform: liveOffer.platform,
        window_minutes: Math.round(liveChoice.windowSeconds / 60),
        follow: liveChoice.follow,
        elapsed_minutes: Math.round(liveOffer.elapsedSeconds / 60),
        plan: billingSummary?.plan ?? "unknown",
      });
      if (wholeInParts && rangeOffer?.partsOffer && !alreadyProcessing) trackEvent("whole_video_parts_chosen", {
        source_kind: analyticsSourceKind(),
        plan: billingSummary?.plan ?? "unknown",
        parts: rangeOffer.partsOffer.parts,
        duration_minutes: Math.round(rangeOffer.durationSeconds / 60),
      });
      if (requestedPart && chosenLimits && !alreadyProcessing) trackEvent("source_range_chosen", {
        source_kind: analyticsSourceKind(),
        plan: billingSummary?.plan ?? "unknown",
        range_minutes: Math.ceil((requestedPart.end - requestedPart.start) / 60),
        start_minutes: Math.floor(requestedPart.start / 60),
        duration_minutes: Math.round(chosenLimits.durationSeconds / 60),
        over_limit: Boolean(rangeOffer),
      });
      if (!alreadyProcessing) track("task_created", {
        // Analytics keeps ten fields, so workflow runs lead with theirs; plain highlights reports as before.
        ...(activeWorkflow !== "highlights" || sentInstructions ? {
          workflow: activeWorkflow,
          has_instructions: Boolean(sentInstructions),
          part_count: activeWorkflow === "series" ? partCount : null,
        } : {}),
        source_type: sourceType,
        caption_template: fxFields.caption_template,
        output_format: outputFormat,
        add_subtitles: addSubtitles,
        include_broll: brollAvailable && includeBroll,
        cut_long_pauses: cutLongPauses,
        pause_threshold_ms: normalizedPauseThreshold,
        remove_filler_words: removeFillerWords,
        filtered_words: normalizedFilteredWords,
        processing_mode: "fast",
      });
      if (freePreview && startResult.task_id && !alreadyProcessing) {
        trackTillyGoal("preview_task_created");
        emitPebble("pebble:preview-started", { taskId: String(startResult.task_id) });
      }
      window.location.href = taskPathFromCreate(startResult);
    } catch (error) {
      console.error("Error processing video:", error);
      setError(error instanceof Error ? error.message : t("errors.processVideo"));
      setIsLoading(false);
      setStatusMessage("");
    }
  };

  if (isPending || !session?.user) {
    return (
      <div className="flex min-h-screen items-center justify-center p-4">
        <div className="w-full max-w-2xl space-y-4">
          <Skeleton className="mx-auto h-9 w-64" />
          <Skeleton className="h-36 w-full rounded-2xl" />
        </div>
      </div>
    );
  }

  const limitNote = billingSummary?.max_youtube_duration_seconds
    ? t("limitNote", {
        plan: tCommon(`plans.${billingPlanMessageKey(billingSummary.plan)}`),
        minutes: billingSummary.max_youtube_duration_seconds / 60,
      })
    : null;

  return (
    <AppShell tour={{ busy: hasSource || isLoading || upgradeReason !== null, onWorkflow: previewWorkflow, onEnd: endTour, onSettingsSection: openSettingsSection }}>
      <main className="mx-auto w-full max-w-4xl px-4 pb-20 pt-8 sm:px-8 md:pt-[clamp(3rem,9vh,7rem)]">
        {billingSummary?.cancel_at && billingSummary.subscription_provider === "stripe" && (
          <SubscriptionCancelBanner
            cancelAt={billingSummary.cancel_at}
            onRestarted={() => updateBillingSummary({ cancel_at: null })}
            className="mb-8"
          />
        )}
        {upgradeState?.needsPayment && <PaymentFailedBanner className="mb-8" teamId={billingTeamId} />}

        <div className="animate-rise">
          <h1 className="text-balance break-words text-center font-display text-[32px] font-[620] leading-[1.12] tracking-[-0.045em] sm:text-[44px]">
            {greetingText(t, session.user.name)}
          </h1>
          {/* The picker explains itself. */}
          {!workflowsEnabled && (
            <p className="mt-2.5 text-center text-[15px] text-balance text-muted-foreground sm:text-[17px]">
              {t("subtitle")}
            </p>
          )}

          {/* While the first clip is free, Agent offers the plans when it's ready; no upsell here. */}
          {upgradeState && billingSummary && !preview?.active && (billingTeamId
            ? <TeamStatusNudge state={upgradeState} billing={billingSummary} teamRole={teamRole} />
            : <PlanStatusNudge state={upgradeState} onUpgrade={openUpgrade} />)}

          <VideoDownloadStatus />

          <form
            data-tour="composer"
            noValidate
            onSubmit={handleSubmit}
            onDragOver={(event) => { event.preventDefault(); if (!controlsDisabled) setIsDragging(true); }}
            onDragLeave={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setIsDragging(false); }}
            onDrop={(event) => {
              event.preventDefault();
              setIsDragging(false);
              if (!controlsDisabled) attachFile(event.dataTransfer.files?.[0] ?? null);
            }}
            className={cn(
              "app-composer mt-8",
              isDragging && "ring-2 ring-brand",
            )}
          >
            <input
              id="video-upload"
              type="file"
              accept="video/*"
              ref={fileInputRef}
              aria-describedby="source-limits"
              onChange={(event) => attachFile(event.target.files?.[0] ?? null)}
              disabled={controlsDisabled}
              className="hidden"
            />

            {isDragging && (
              <div className="pointer-events-none absolute inset-0 z-10 flex flex-col items-center justify-center gap-2 rounded-2xl bg-background/95 text-sm font-medium">
                <UploadIcon className="size-6 text-brand" />{t("drop")}
              </div>
            )}

            {workflowsEnabled && (
              <>
                <p id="what-to-make" className="sr-only">{t("whatToMake")}</p>
                <WorkflowPicker value={activeWorkflow} onChange={chooseWorkflow} disabled={controlsDisabled} available={offeredWorkflows} labelId="what-to-make" />
                {sourceTooShort && sourceSeconds !== null && (
                  <p role="status" className="px-5 pt-2 text-xs text-muted-foreground">
                    {t(`tooShort.${activeWorkflow}`, { duration: formatDuration(sourceSeconds) })}{" "}
                    <button type="button" onClick={() => chooseWorkflow("highlights")} className="font-medium text-foreground underline-offset-2 hover:underline">
                      {t("tooShort.useHighlights")}
                    </button>
                  </p>
                )}
                {!sourceTooShort && partsProblem && <p role="status" className="px-5 pt-2 text-xs text-muted-foreground">{partsProblem}</p>}
              </>
            )}

            <div data-tour="composer-source" className="flex items-start gap-3 py-3 pl-[1.125rem] pr-2 sm:py-4 sm:pl-[1.375rem] sm:pr-3">
              {file ? (
                <div className="flex min-w-0 flex-1 items-center gap-3 rounded-xl bg-background p-2 pr-3">
                  <span className="flex size-11 shrink-0 items-center justify-center rounded-lg bg-foreground text-background"><VideoIcon className="size-5" /></span>
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium">{file.name}</p>
                    <p className="text-xs text-muted-foreground">{t("readyToUpload", { size: formatBytes(file.size) })}</p>
                  </div>
                  <button type="button" onClick={() => attachFile(null)} disabled={isLoading} aria-label={t("removeFile")} className="rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-foreground">
                    <CloseIcon className="size-4" />
                  </button>
                </div>
              ) : (
                <>
                  {youtubeThumbnailUrl ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={youtubeThumbnailUrl} alt="" className="mt-0.5 hidden h-11 w-[78px] shrink-0 rounded-lg object-cover sm:block" />
                  ) : urlSource && (
                    <span className="flex h-11 shrink-0 items-center text-muted-foreground"><VideoSourceIcon source={urlSource} className="size-5 text-[10px]" aria-hidden /></span>
                  )}
                  <div className="grid min-w-0 flex-1 items-center">
                    <label htmlFor="youtube-url" className="sr-only">{t("youtubeUrl")}</label>
                    <input
                      id="youtube-url"
                      ref={urlInputRef}
                      type="url"
                      autoFocus
                      autoComplete="off"
                      placeholder={t("pasteLink")}
                      aria-describedby="source-limits"
                      value={url}
                      onPaste={() => {
                        pastedIntoUrl.current = true;
                        // A paste that changes nothing fires no change event.
                        requestAnimationFrame(() => { pastedIntoUrl.current = false; });
                      }}
                      onChange={(e) => changeUrl(e.target.value)}
                      onBlur={(e) => { rescueSource(e.target.value); }}
                      onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) void handleSubmit(); }}
                      disabled={controlsDisabled}
                      className="col-start-1 row-start-1 h-11 w-full min-w-0 text-ellipsis bg-transparent text-base outline-none placeholder:text-transparent disabled:cursor-not-allowed"
                    />
                    {!url && <LinkPlaceholder text={t("pasteLink")} upload={t("orUpload")} />}
                  </div>
                  <Button type="button" variant="secondary" size="sm" onClick={() => fileInputRef.current?.click()} disabled={controlsDisabled} aria-label={t("uploadFile")} aria-describedby="source-limits" className="my-1.5">
                    {t("upload")}
                  </Button>
                </>
              )}
            </div>

            {liveOffer && liveChoice && (
              <div ref={(node) => { livePanelRef.current = node; }} className="relative flex items-start gap-2 pb-3 pl-[2.875rem] pr-3 sm:pl-[3.125rem] sm:pr-4">
                <SourceBranch continues={activeWorkflow === "topic" || (instructionsOffered && instructionsOpen)} />
                <span className="mt-1 flex size-9 shrink-0 items-center justify-center rounded-lg bg-background"><span aria-hidden className="size-2 rounded-full bg-red-500" /></span>
                <LiveStreamPanel
                  offer={liveOffer}
                  choice={liveChoice}
                  onChoiceChange={setLiveChoice}
                  onUpgrade={() => openUpgrade({ kind: "live" })}
                  upgrade={liveUpgrade}
                  pastBroadcastsUrl={liveChannelVideosUrl(url)}
                  busy={isLoading}
                />
              </div>
            )}

            {partLimits && (
              <div ref={clipPartRef} className="relative flex items-start gap-2 pb-3 pl-[2.875rem] pr-3 sm:pl-[3.125rem] sm:pr-4">
                <SourceBranch continues={instructionsOffered && instructionsOpen} />
                <span className="mt-1 flex size-9 shrink-0 items-center justify-center rounded-lg bg-background text-muted-foreground"><ClipIcon className="size-4" aria-hidden /></span>
                <ClipPartRow limits={partLimits} part={pickedPart} onPartChange={setPickedPart} disabled={controlsDisabled} />
              </div>
            )}

            {activeWorkflow === "topic" && (
              <div className="relative flex items-start gap-2 pb-2 pl-[2.875rem] pr-3 sm:pl-[3.125rem] sm:pr-4">
                <SourceBranch continues={instructionsOffered && instructionsOpen} />
                <span className="mt-1 flex size-9 shrink-0 items-center justify-center rounded-lg bg-background text-muted-foreground"><TopicIcon className="size-4" aria-hidden /></span>
                <div className="min-w-0 flex-1">
                  <label htmlFor="workflow-topic" className="sr-only">{t("topic.label")}</label>
                  <input
                    id="workflow-topic"
                    ref={topicInputRef}
                    type="text"
                    autoComplete="off"
                    maxLength={TOPIC_MAX_CHARS}
                    placeholder={t("topic.placeholder")}
                    value={topic}
                    onChange={(e) => setTopic(e.target.value)}
                    onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void handleSubmit(); } }}
                    aria-invalid={showTopicIssue && topicProblem ? true : undefined}
                    aria-describedby={showTopicIssue && topicProblem ? "workflow-topic-issue" : undefined}
                    disabled={controlsDisabled}
                    className="h-11 w-full text-ellipsis bg-transparent text-base outline-none placeholder:text-sm placeholder:text-muted-foreground sm:placeholder:text-base disabled:cursor-not-allowed"
                  />
                  {showTopicIssue && topicProblem && (
                    <p id="workflow-topic-issue" role="alert" className="pb-1 text-xs text-destructive">
                      {topicProblem === "TOPIC_TOO_LONG" ? t("workflowErrors.TOPIC_TOO_LONG") : t("topic.required")}
                    </p>
                  )}
                </div>
              </div>
            )}

            {instructionsOffered && instructionsOpen && (
              <div className="relative flex items-start gap-2 pb-2 pl-[2.875rem] pr-3 sm:pl-[3.125rem] sm:pr-4">
                <SourceBranch />
                <span className="mt-1 flex size-9 shrink-0 items-center justify-center rounded-lg bg-background text-muted-foreground"><MessageIcon className="size-4" aria-hidden /></span>
                <div className="min-w-0 flex-1">
                  <textarea
                    id="workflow-instructions"
                    ref={instructionsRef}
                    rows={1}
                    aria-label={t("instructions.chip")}
                    maxLength={INSTRUCTIONS_MAX_CHARS}
                    placeholder={t(`instructions.placeholder.${activeWorkflow}`)}
                    value={instructions}
                    onChange={(e) => setInstructions(e.target.value)}
                    onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void handleSubmit(); } }}
                    disabled={controlsDisabled}
                    className="block field-sizing-content max-h-60 min-h-11 w-full resize-none bg-transparent py-2.5 text-base outline-none placeholder:text-sm placeholder:text-muted-foreground sm:placeholder:text-base disabled:cursor-not-allowed"
                  />
                  {instructionsUsed >= INSTRUCTIONS_COUNTER_FROM && (
                    <p className={cn("pb-1 text-right text-xs tabular-nums", instructionsTooLong ? "text-destructive" : "text-muted-foreground")}>
                      {t("instructions.counter", { used: instructionsUsed, max: INSTRUCTIONS_MAX_CHARS })}
                    </p>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setInstructions("");
                    setInstructionsOpen(false);
                    // The note and the suggestion were about the request that was just removed.
                    if (rescue?.kind === "moved") { setRescue(null); setSuggestion(null); }
                  }}
                  disabled={controlsDisabled}
                  aria-label={t("instructions.remove")}
                  className="mt-2.5 rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
                >
                  <CloseIcon className="size-4" />
                </button>
              </div>
            )}

            {(rescue || suggestion?.workflow) && (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 pb-2 pl-[1.125rem] pr-3 text-xs text-muted-foreground sm:pl-[1.375rem] sm:pr-4">
                {rescue?.kind === "moved" && (
                  <span role="status">
                    {t("urlRescue.moved", { text: excerpt(rescue.text) })}{" "}
                    <button type="button" onClick={undoRescue} className="font-medium text-foreground underline-offset-2 hover:underline">{t("urlRescue.undo")}</button>
                  </span>
                )}
                {rescue?.kind === "notALink" && (
                  <>
                    <span role="status">{t("urlRescue.notALink")}</span>
                    <Chip onClick={moveToInstructions} disabled={controlsDisabled}>
                      <MessageIcon className="size-3.5" />{t("urlRescue.moveToInstructions")}
                    </Chip>
                  </>
                )}
                {suggestion?.workflow && (
                  <Chip onClick={() => applySuggestion(suggestion)} disabled={controlsDisabled}>
                    <SparklesIcon className="size-3.5" />
                    {suggestion.workflow === "series" && suggestion.partCount
                      ? t("suggestWorkflow.seriesCount", { count: suggestion.partCount })
                      : suggestion.workflow === "topic" && suggestion.topic
                        ? t("suggestWorkflow.topic", { topic: excerpt(suggestion.topic, 40) })
                        : t(`suggestWorkflow.${suggestion.workflow}`)}
                  </Chip>
                )}
              </div>
            )}

            <div className="flex items-center gap-1.5 px-2 pb-2 sm:px-3 sm:pb-3">
              {/* Once open, the row above has the text and its own way to remove it. */}
              {instructionsOffered && !instructionsOpen && (
                <Button type="button" variant="secondary" size="sm" data-tour="instructions" onClick={openInstructions} disabled={controlsDisabled}>
                  <PlusIcon className="size-3.5" /><span className={cn(selectedPreset && "max-sm:sr-only")}>{t("instructions.chip")}</span>
                </Button>
              )}

              <ComposerPresets presets={presets} failed={presetsQuery.isError} selected={selectedPreset} fleece={fleece} look={look} templates={availableTemplates} disabled={controlsDisabled}
                open={presetsOpen} onOpenChange={setPresetsOpen} onSelect={selectPreset} />

              <ComposerSettings
                label={t("composerSettings.chip")}
                footer={
                  <div className="flex shrink-0 items-center justify-between gap-2">
                    <button type="button" disabled={controlsDisabled} onClick={resetCreateSettings} className="h-10 rounded-lg px-3 text-left text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50">{t("composerSettings.reset")}</button>
                    <Popover>
                      <PopoverTrigger asChild>
                        <button type="button" aria-label={t("composerSettings.limits")} title={t("composerSettings.limits")} className="flex size-10 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                          <InfoIcon className="size-4" />
                        </button>
                      </PopoverTrigger>
                      <PopoverContent align="end" collisionPadding={12} aria-label={t("composerSettings.limits")} className="w-[min(92vw,320px)] space-y-2 rounded-2xl text-xs text-muted-foreground">
                        <p>{t("uploadLimits", { size: formatUploadLimit(uploadLimitBytes) })}</p>
                        {limitNote && <p>{limitNote}</p>}
                        {workflowsEnabled && <button type="button" onClick={() => window.location.assign("/?tour=workflows")} className="block font-medium text-foreground underline-offset-2 hover:underline">{t("composerSettings.tour")}</button>}
                        <p>
                          {t.rich("completionEmails", {
                            settings: (chunks) => (
                              <Link href="/settings" className="font-medium text-foreground underline-offset-2 hover:underline">{chunks}</Link>
                            ),
                          })}
                        </p>
                      </PopoverContent>
                    </Popover>
                  </div>
                }
                sections={[
                  { id: "length", label: lengthText("picker"), value: lengthText(selectedLength), content: (
                    <>
                  <div role="radiogroup" aria-label={lengthText("title")} aria-describedby="clip-length-hint" className="-mx-3 grid">
                    {CLIP_LENGTHS.map((length) => (
                      <button type="button" role="radio" aria-checked={selectedLength === length} disabled={controlsDisabled} key={length} onClick={() => (usesWorkflowLength ? setWorkflowLength(length) : chooseClipLength(length))} className={cn("flex items-center justify-between rounded-lg px-3 py-2.5 text-sm transition-colors hover:bg-muted disabled:opacity-50", selectedLength === length && "bg-muted font-semibold")}>
                        <span>{lengthText(length)}</span>
                        {selectedLength === length && <CheckIcon className="size-4" />}
                      </button>
                    ))}
                  </div>
                  <p id="clip-length-hint" className="sr-only">{lengthText("hint")}</p>
                  {!usesWorkflowLength && clipLengthSaveError && <p role="status" className="mt-2 text-xs text-destructive">{t("clipLength.saveError")}</p>}
                    </>
                  ) },
                  ...(activeWorkflow === "series" ? [{ id: "parts", label: t("parts.title"), value: partLabel, content: (
                    <>
                    <div role="radiogroup" aria-label={t("parts.title")} className="grid grid-cols-4 gap-1">
                      {partOptions.map((option) => {
                        const checked = partCount === option;
                        const tooMany = typeof option === "number" && maxPartsThatFit !== null && option > maxPartsThatFit;
                        return (
                          <button
                            key={option}
                            type="button"
                            role="radio"
                            aria-checked={checked}
                            aria-label={option === "auto" ? t("parts.auto") : t("parts.count", { count: option })}
                            disabled={controlsDisabled || tooMany}
                            onClick={() => { setPartCount(option); setError(null); }}
                            className={cn(
                              "flex h-9 items-center justify-center rounded-lg text-sm tabular-nums hover:bg-muted disabled:opacity-40",
                              option === "auto" && "col-span-4 justify-between px-3",
                              checked && "bg-muted font-medium",
                            )}
                          >
                            {option === "auto" ? <><span>{t("parts.auto")}</span>{checked && <CheckIcon className="size-4" />}</> : option}
                          </button>
                        );
                      })}
                    </div>
                    <p className="mt-2 text-xs text-muted-foreground">{t("parts.autoHint")}</p>
                    </>
                  ) }] : []),
                  { id: "captions", label: t("captions"), value: captionSummary, action: <Switch id="add-captions" aria-label={t("captions")} checked={addSubtitles} onCheckedChange={setAddSubtitles} disabled={controlsDisabled} />, content: (
                      <div className={cn("space-y-3", !addSubtitles && "pointer-events-none opacity-50")} inert={!addSubtitles}>
                        <CaptionStyleTiles options={captionOptions} value={shownTemplate} onChange={byHand(setCaptionTemplate)} disabled={controlsDisabled} />
                        {captionDescription && <p className="text-xs text-muted-foreground">{captionDescription}</p>}
                        <Disclosure label={t("customize")} count={customCount} open={customizeOpen ?? customized} onOpenChange={setCustomizeOpen} className="pt-1">
                          <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_132px]">
                            <div className="min-w-0 space-y-3">
                        <div className="space-y-2">
                          <div className="flex items-center justify-between gap-2">
                            <label className="text-sm">{t("font")}</label>
                            <input ref={fontUploadInputRef} type="file" accept=".ttf,.otf" onChange={handleFontUpload} className="hidden" />
                            <Button type="button" variant="ghost" size="sm" className="h-7 text-xs" disabled={controlsDisabled || isUploadingFont} onClick={() => canUploadCustomFonts ? fontUploadInputRef.current?.click() : openUpgrade({ kind: "custom_fonts" })}>
                              <UploadIcon className="size-3" />{isUploadingFont ? t("status.uploadingFont") : t("uploadFont")}
                            </Button>
                          </div>
                          {!canUploadCustomFonts && (
                            <button type="button" onClick={() => openUpgrade({ kind: "custom_fonts" })} className="text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground">
                              {t("customFontsPaid")}
                            </button>
                          )}
                          {availableFonts.length > FONT_SEARCH_THRESHOLD && (
                            <Input value={fontSearch} onChange={(e) => setFontSearch(e.target.value)} placeholder={t("searchFonts")} className="h-8" />
                          )}
                          <Select value={fontFamily ?? FONT_TEMPLATE_DEFAULT_VALUE} onValueChange={(value) => byHand(setFontFamily)(value === FONT_TEMPLATE_DEFAULT_VALUE ? null : value)}>
                            <SelectTrigger className="w-full"><SelectValue placeholder={t("templateDefault")} /></SelectTrigger>
                            <SelectContent>
                              <SelectItem value={FONT_TEMPLATE_DEFAULT_VALUE}>{t("templateDefault")}</SelectItem>
                              {filteredFonts.map((font) => (
                                <FontSelectOption key={font.name} font={font} />
                              ))}
                              {availableFonts.length > 0 && filteredFonts.length === 0 && <SelectItem value="__no_match__" disabled>{t("noFontMatch")}</SelectItem>}
                            </SelectContent>
                          </Select>
                          {fontLoadError && <p className="text-xs text-amber-700 dark:text-amber-400">{fontLoadError}</p>}
                        </div>
                        <CaptionSizeControl value={fontSize} onChange={byHand(setFontSize)} disabled={controlsDisabled} />
                        <div className="space-y-2">
                          <p className="text-sm">{t("color")}</p>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <button type="button" onClick={() => byHand(setFontColor)(null)} className={cn("h-7 rounded-md px-2.5 text-xs", fontColor === null ? "bg-foreground text-background" : "bg-muted hover:bg-accent")}>{t("template")}</button>
                            {COLOR_SWATCHES.map((color) => (
                              <button key={color} type="button" onClick={() => byHand(setFontColor)(color)} title={color} aria-label={t("captionColor", { color })}
                                className={cn("size-7 rounded-full border-2 transition-transform hover:scale-110", fontColor === color ? "border-foreground" : "border-border")}
                                style={{ backgroundColor: color }} />
                            ))}
                            <label className="relative size-7 cursor-pointer overflow-hidden rounded-full border-2 border-dashed border-border" title={t("customColor")}>
                              <input type="color" value={fontColor ?? "#FFFFFF"} onChange={(e) => byHand(setFontColor)(e.target.value)} className="absolute inset-0 cursor-pointer opacity-0" aria-label={t("customCaptionColor")} />
                              <span className="absolute inset-1 rounded-full bg-[conic-gradient(red,yellow,lime,cyan,blue,magenta,red)]" />
                            </label>
                          </div>
                        </div>
                              {customized && (
                                <button type="button" className="text-xs text-muted-foreground underline-offset-2 hover:underline" onClick={() => { setFontFamily(null); setFontSize(null); setFontColor(null); }}>
                                  {t("resetTemplate")}
                                </button>
                              )}
                            </div>
                            <div className="hidden sm:block">
                      {fxTemplateSelected && isFxTemplate(shownTemplate) ? (
                        <div className="overflow-hidden rounded-xl shadow-inner">
                          <CaptionStyleCanvas template={shownTemplate} line={t("animatedCaptions.demoLine")} sticker={t("animatedCaptions.demoSticker")} />
                        </div>
                      ) : (
                        <CaptionPreview
                          thumbnail={youtubeThumbnailUrl}
                          fontFamily={previewFontFamily}
                          fontSize={previewFontSize}
                          color={previewFontColor}
                        />
                      )}
                              <p className="mt-2 text-center text-[11px] text-muted-foreground">{t("livePreview")}</p>
                            </div>
                          </div>
                        </Disclosure>
                      </div>
                  ) },
                  ...(fxEnabled && editStylesInfo ? [{ id: "edits", label: t("edits.section"), value: t(`edits.intensity.${editStyle.intensity}.label`), content: (
                    <EditIntensity value={editStyle} onChange={setEditStyle} info={editStylesInfo} disabled={controlsDisabled}>
                      {brollAvailable && brollRow}
                    </EditIntensity>
                  ) }] : []),
                  { id: "framing", label: t("framing"), value: t(`framingOptions.${outputFormat}.label`), content: (
                    <>
                  <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label={t("framing")}>
                    {FRAMING_IDS.map((id) => (
                      <button
                        key={id}
                        type="button"
                        role="radio"
                        aria-checked={outputFormat === id}
                        onClick={() => setOutputFormat(id)}
                        className={cn("rounded-xl p-3 text-left transition-colors hover:bg-muted", outputFormat === id && "bg-accent hover:bg-accent")}
                      >
                        <FramingGlyph kind={id} />
                        <span className="mt-2 block text-sm font-medium">{t(`framingOptions.${id}.label`)}</span>
                        <span className="block text-xs text-muted-foreground">{t(`framingOptions.${id}.hint`)}</span>
                      </button>
                    ))}
                  </div>
                    </>
                  ) },
                  { id: "logo", label: t("logo.title"), value: logo?.enabled ? t("composerSettings.on") : t("composerSettings.off"), action: logo && <Switch aria-label={t("logo.show")} checked={logo.enabled} onCheckedChange={(enabled) => setLogo({ ...logo, enabled })} disabled={controlsDisabled} />, content: (
                    <div data-tour="composer-logo" className="space-y-3">
                      <p className="text-xs text-muted-foreground">{t("logo.hint")}</p>
                      <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_auto]">
                        <LogoControls showSwitch={false} logo={logo} disabled={controlsDisabled} onChange={setLogo} onRemove={() => setLogo(null)} />
                        <div className={cn("relative mx-auto overflow-hidden rounded-xl bg-stone-800", outputFormat === "original" ? "aspect-video w-48 self-start" : "aspect-[9/16] w-36")}>
                          {youtubeThumbnailUrl
                            ? <div className="absolute inset-0 scale-110 bg-cover bg-center blur-[2px]" style={{ backgroundImage: `url(${youtubeThumbnailUrl})` }} />
                            : <div className="absolute inset-0 bg-[radial-gradient(circle_at_50%_30%,oklch(0.55_0.05_50),oklch(0.22_0.01_50))]" />}
                          {/* Where the hook title and the captions go, so the logo can be kept clear of them. */}
                          {outputFormat !== "original" && <p aria-hidden className="absolute inset-x-2 top-[12%] text-center text-[9px] font-bold leading-tight text-white/60">{t("previewHook")}</p>}
                          {outputFormat !== "original" && addSubtitles && <span aria-hidden className="absolute inset-x-6 top-[76%] h-2 rounded-full bg-white/35" />}
                          {logo?.enabled && (
                            <LogoLayer logo={logo} frame={outputFormat === "original" ? { width: 1920, height: 1080 } : { width: 1080, height: 1920 }} disabled={controlsDisabled} onChange={setLogo} />
                          )}
                        </div>
                      </div>
                    </div>
                  ) },
                  { id: "cleanup", label: t("cleanup"), value: cleanupCount > 0 ? t("composerSettings.on") : t("composerSettings.off"), content: (
                    <div className="space-y-4">
                  <div className="flex items-center justify-between gap-4">
                    <div>
                      <label htmlFor="cut-pauses" className="text-sm font-medium">{t("shortenPauses")}</label>
                      <p className="text-xs text-muted-foreground">{t("shortenPausesHint")}</p>
                    </div>
                    <Switch id="cut-pauses" checked={cutLongPauses} onCheckedChange={setCutLongPauses} />
                  </div>
                  <div className="flex items-center justify-between gap-4">
                    <div>
                      <label htmlFor="filler-words" className="text-sm font-medium">{t("removeFillers")}</label>
                      <p className="text-xs text-muted-foreground">{t("removeFillersHint")}</p>
                    </div>
                    <Switch id="filler-words" checked={removeFillerWords} onCheckedChange={setRemoveFillerWords} />
                  </div>
                  <Disclosure label={t("cleanupMore")} count={cleanupTuned} open={cleanupMoreOpen ?? cleanupTuned > 0} onOpenChange={setCleanupMoreOpen} className="pt-1">
                    <div className="space-y-3">
                      <div className="space-y-1.5">
                        <label htmlFor="pause-threshold" className="text-xs font-medium text-muted-foreground">{t("pauseThreshold")}</label>
                        <Input id="pause-threshold" type="number" min={250} max={3000} step={50} value={pauseThresholdMs} onChange={(e) => setPauseThresholdMs(e.target.value)} disabled={!cutLongPauses} className="h-8 w-28" />
                      </div>
                      <div className="space-y-1.5">
                        <label htmlFor="filtered-words" className="text-xs font-medium text-muted-foreground">{t("extraWords")}</label>
                        <Input id="filtered-words" value={filteredWords} onChange={(e) => setFilteredWords(e.target.value)} placeholder={t("extraWordsPlaceholder")} className="h-8" />
                      </div>
                    </div>
                  </Disclosure>
                    </div>
                  ) },
                  ...(brollAvailable && !brollInEdits ? [{ id: "broll", label: t("broll"), value: includeBroll ? t("composerSettings.on") : t("composerSettings.off"), content: brollRow }] : []),
                  ...(workflowsEnabled && advancedSchema.length > 0 ? [{ id: "advanced", label: t("advanced.chip"), value: advancedCount > 0 ? String(advancedCount) : undefined, content: (
                    <WorkflowAdvancedSettings
                      schema={advancedSchema}
                      values={advancedValues}
                      onChange={(values) => setAdvancedByWorkflow((current) => ({ ...current, [activeWorkflow]: values }))}
                      disabled={controlsDisabled}
                    />
                  ) }] : []),
                ]}
                trigger={
                  <Button type="button" variant="secondary" size="sm" data-tour="composer-settings" disabled={controlsDisabled} className="min-w-0 shrink">
                    <span className="sr-only">{t("composerSettings.chip")}: </span>
                    <span className="truncate">{lengthSummary}</span>
                    {settingsSummary && <span className="min-w-0 truncate font-normal text-muted-foreground max-sm:sr-only">{settingsSummary}</span>}
                    <ChevronDownIcon className="size-3 shrink-0 opacity-60" />
                  </Button>
                }
              />

              <div className="ml-auto flex shrink-0 items-center gap-1 sm:gap-2">
                {/* The shortcut hint gives way to the workflow chips; empty, it takes no room. */}
                <span className="hidden text-xs text-muted-foreground sm:inline-flex sm:items-center sm:gap-1 sm:empty:hidden">
                  {isLoading ? <span role="status">{statusMessage || t("status.working")}</span> : hasSource && !workflowsEnabled ? <><Kbd>⌘</Kbd><Kbd>↵</Kbd></> : null}
                </span>
                <Button
                  type="submit"
                  size="icon"
                  data-tour="composer-generate"
                  aria-label={liveSubmitLabel ?? t(`generateByWorkflow.${activeWorkflow}`)}
                  title={liveSubmitLabel ?? undefined}
                  disabled={!hasSource || isLoading || lengthLoading || awaitingWorkflows || awaitingEditStyles || topicProblem !== null || instructionsTooLong || advancedProblem !== null}
                  className="size-10 rounded-xl bg-brand text-brand-foreground hover:bg-brand/85 active:scale-95 disabled:bg-foreground/[0.07] disabled:text-muted-foreground disabled:opacity-100 disabled:shadow-none"
                >
                  {isLoading ? <LoadingIcon className="size-4 animate-spin" /> : <ArrowUpIcon className="size-5" />}
                </Button>
              </div>
            </div>
          </form>

          {liveClippingOn && billingSummary?.can_clip_live && !url.trim() && !file && (
            <p data-tour="live-hint" className="mt-3 flex items-center justify-center gap-1.5 text-center text-xs text-muted-foreground">
              <span aria-hidden className="inline-flex size-1.5 shrink-0 rounded-full bg-red-500" />
              {t("liveHint")}
            </p>
          )}
          {agentMoved && (
            <p className="mt-3 text-center text-xs text-muted-foreground">
              <Link href="/agent" className="inline-flex items-center gap-1.5 underline-offset-2 hover:text-foreground hover:underline">
                <PebbleIcon className="size-3.5" />{t("agentMoved")}
              </Link>
            </p>
          )}

          {isLoading && statusMessage && <p role="status" className="mt-3 text-center text-sm text-muted-foreground sm:hidden">{statusMessage}</p>}

          {resumed && resumeState && (
            <ResumeBanner
              state={resumeState}
              pending={resumed.pending}
              coversWhole={coversWholeVideo(resumed.pending, billingSummary)}
              onDismiss={() => setResumed(null)}
            />
          )}

          {rangeOffer && sourceRange && (
            <TooLongPanel
              ref={rangePanelRef}
              offer={{ ...rangeOffer, partsOffer: wholeOffer }}
              range={sourceRange}
              onRangeChange={setSourceRange}
              nextPlan={tooLongUpgradePlan}
              nextPlanMaxSeconds={nextPlanMaxSeconds}
              // Only an existing Stripe subscription changes plans with a prorated difference to show.
              showProratedPrice={Boolean(upgradeState?.isPaid && billingSummary?.subscription_provider === "stripe")}
              onUpgrade={async (nextPlan, priceShown) => {
                trackEvent("video_too_long_upgrade_clicked", {
                  plan: billingSummary?.plan ?? "unknown",
                  target_plan: nextPlan.id,
                  duration_minutes: Math.round(rangeOffer.durationSeconds / 60),
                  covers_whole_video: nextPlanMaxSeconds !== null && rangeOffer.durationSeconds <= nextPlanMaxSeconds,
                  price_shown: priceShown,
                });
                // Checkout comes back here with this link in the form, on the same billing period.
                savePendingGeneration({
                  url: file ? null : url.trim(),
                  fileName: file?.name ?? null,
                  durationSeconds: rangeOffer.durationSeconds,
                  live: false,
                  plan: nextPlan.id,
                });
                try {
                  await startUpgrade(nextPlan.id, "video_too_long", billingSummary?.billing_interval ?? "month", RESUME_RETURN_PATH);
                } catch (upgradeError) {
                  clearPendingGeneration();
                  throw upgradeError;
                }
              }}
              onSubmit={() => void handleSubmit()}
              onSubmitWhole={() => void handleSubmit(undefined, true)}
              onCancel={() => { setUrl(""); attachFile(null); }}
              busy={isLoading}
              problem={rangeProblem}
            />
          )}

          {lengthError && <LengthProblemAlert problem={lengthError} />}

          {error && (
            <Alert className="mt-4 border-red-200 bg-red-50 dark:border-red-900/60 dark:bg-red-950/40">
              <AlertIcon className="h-4 w-4 text-red-500" />
              <AlertDescription className="text-sm text-red-700 dark:text-red-300">{error}</AlertDescription>
            </Alert>
          )}

          <p id="source-limits" className="sr-only">
            {t("uploadLimits", { size: formatUploadLimit(uploadLimitBytes) })}{limitNote ? ` ${limitNote}` : ""}
          </p>
        </div>

        <section className="mt-12 md:mt-16" aria-labelledby="recent-heading">
          <div className="mb-4 flex items-end justify-between">
            <h2 id="recent-heading" className="font-display text-lg font-semibold tracking-tight">{t("recent")}</h2>
            {recent && recent.length > 0 && (
              <Link href="/list" className="group flex min-h-7 items-center gap-1 rounded-md text-sm font-medium text-muted-foreground transition-colors hover:text-foreground max-[360px]:mr-9">
                {t("viewLibrary")}<ArrowRightIcon className="size-3.5 transition-transform group-hover:translate-x-0.5" />
              </Link>
            )}
          </div>
          {recent === null ? (
            <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
              {[0, 1, 2, 3].map((key) => <Skeleton key={key} className="aspect-[3/4] rounded-xl" />)}
            </div>
          ) : recent.length === 0 ? (
            <div className="py-12 text-center text-sm text-muted-foreground">
              {t("recentEmpty")}
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-x-4 gap-y-6 sm:grid-cols-3 lg:grid-cols-4">
              {recent.map((generation) => <GenerationCard key={generation.id} generation={generation} />)}
            </div>
          )}
        </section>
      </main>
      <UpgradeDialog
        open={upgradeReason !== null}
        onOpenChange={(open) => { if (!open) setUpgradeReason(null); }}
        reason={upgradeReason ?? lastUpgradeReason}
        billing={billingSummary}
        source="home"
        // With a video in the form, checkout comes back here and puts it back; otherwise to Settings.
        returnTo={urlSource || file ? RESUME_RETURN_PATH : undefined}
        onCheckoutStart={(plan) => {
          if (!urlSource && !file) return;
          savePendingGeneration({
            url: file ? null : url.trim(),
            fileName: file?.name ?? null,
            durationSeconds: null,
            live: (upgradeReason ?? lastUpgradeReason).kind === "live",
            plan,
          });
        }}
        onCheckoutFailed={clearPendingGeneration}
      />
    </AppShell>
  );
}

/** Shown when a source is over the plan's per-video limit: pick a part of it to clip, or compare plans. */
function TooLongPanel({ ref, offer, range, onRangeChange, nextPlan, nextPlanMaxSeconds, showProratedPrice, onUpgrade, onSubmit, onSubmitWhole, onCancel, busy, problem }: {
  ref: React.Ref<HTMLElement>;
  offer: { durationSeconds: number; maxSeconds: number; minSeconds: number; partsOffer?: PartsOffer };
  range: SourceRange;
  onRangeChange: (range: SourceRange) => void;
  nextPlan: PublicBillingPlan | null;
  /** The next plan's per-video cap in seconds, as the server states it. */
  nextPlanMaxSeconds: number | null;
  /** Ask Stripe what the plan change costs for the rest of this billing period. */
  showProratedPrice: boolean;
  onUpgrade: (plan: PublicBillingPlan, priceShown: boolean) => Promise<void>;
  onSubmit: () => void;
  /** Clip the whole video in parts (only offered when `offer.partsOffer.allowed`). */
  onSubmitWhole: () => void;
  onCancel: () => void;
  busy: boolean;
  problem: string | null;
}) {
  const t = useTranslations("home.tooLongPanel");
  const plans = useBillingPlanText();
  const locale = useLocale();
  const headingId = useId();
  const [upgrading, setUpgrading] = useState(false);
  usePageRestored(() => setUpgrading(false));
  const [upgradeFailed, setUpgradeFailed] = useState(false);
  const prorated = useProratedUpgradePrice(nextPlan && showProratedPrice ? nextPlan.id : null);
  const upgrade = async (plan: PublicBillingPlan) => {
    setUpgrading(true);
    setUpgradeFailed(false);
    try {
      await onUpgrade(plan, prorated !== null);
    } catch {
      setUpgradeFailed(true);
      setUpgrading(false);
    }
  };
  const nextMinutes = nextPlanMaxSeconds !== null ? Math.round(nextPlanMaxSeconds / 60) : nextPlan?.youtubeMaxMinutes ?? 0;
  // The next plan takes this whole video: say so, it's the reason to upgrade.
  const coversWhole = Boolean(nextPlan && nextPlanMaxSeconds !== null && offer.durationSeconds <= nextPlanMaxSeconds);
  const values = {
    runtime: plans.formatRuntime(offer.durationSeconds),
    minutes: Math.round(offer.maxSeconds / 60),
    plan: nextPlan ? plans.planName(nextPlan.id) : "",
    nextMinutes,
  };
  const price = prorated ? formatMoney(prorated.prorated_amount, prorated.currency, locale) : null;
  const parts = offer.partsOffer;
  const partsValues = parts ? {
    runtime: values.runtime,
    parts: parts.parts,
    partMinutes: Math.round(parts.partSeconds / 60),
    totalMinutes: parts.minutes,
    plan: plans.planName("scale"),
  } : null;
  return (
    <section ref={ref} aria-labelledby={headingId} data-testid="source-range-panel" className="mt-4 rounded-3xl bg-card shadow-surface p-4 sm:p-5">
      <h2 id={headingId} className="font-display text-base font-bold tracking-tight">{t("title", values)}</h2>
      <p className="mt-1 text-sm text-muted-foreground">
        {nextPlan ? t(coversWhole ? "bodyUpgradeWhole" : "bodyUpgrade", values) : t("body", values)}
        {parts && partsValues && !parts.allowed && nextPlan?.id === "scale" && ` ${t("wholeOnCreator", partsValues)}`}
      </p>
      {parts?.allowed && partsValues && (
        <div data-testid="whole-video-parts" className="mt-4 flex flex-col gap-3 rounded-xl bg-foreground/[0.04] p-3 sm:flex-row sm:items-center">
          <div className="min-w-0 text-sm">
            <p className="font-medium">{t("wholeTitle", partsValues)}</p>
            <p className="mt-0.5 text-muted-foreground">{t("wholeBody", partsValues)}</p>
          </div>
          <Button type="button" variant="outline" onClick={onSubmitWhole} disabled={busy} className="h-auto min-h-9 shrink-0 whitespace-normal py-2 sm:ml-auto">
            {busy ? <LoadingIcon className="size-4 animate-spin" /> : null}
            {t("wholeSubmit", partsValues)}
          </Button>
        </div>
      )}
      <SourceRangePicker
        className="mt-4"
        durationSeconds={offer.durationSeconds}
        maxSeconds={offer.maxSeconds}
        minSeconds={offer.minSeconds}
        value={range}
        onChange={onRangeChange}
        disabled={busy}
      />
      <div className="mt-4 flex flex-col-reverse gap-2 sm:flex-row sm:items-center">
        <Button type="button" variant="ghost" onClick={onCancel} disabled={busy} className="sm:mr-auto">{t("cancel")}</Button>
        {nextPlan && (
          <Button type="button" variant="outline" onClick={() => void upgrade(nextPlan)} disabled={busy || upgrading} className="h-auto min-h-9 whitespace-normal py-2 text-center" data-testid="too-long-upgrade">
            {upgrading ? <LoadingIcon className="size-4 animate-spin" /> : <SparklesIcon className="size-4" />}
            {coversWhole
              ? t("upgradeWhole", { plan: plans.planName(nextPlan.id), runtime: values.runtime })
              : t("upgradeTo", { plan: plans.planName(nextPlan.id), minutes: nextMinutes })}
          </Button>
        )}
        <Button type="button" onClick={onSubmit} disabled={busy || problem !== null} className="bg-brand text-brand-foreground hover:bg-brand/90">
          {busy ? <LoadingIcon className="size-4 animate-spin" /> : null}
          {t("submit")}
        </Button>
      </div>
      {nextPlan && price && (
        <p data-testid="too-long-prorated" className="mt-2 text-right text-xs text-muted-foreground">
          {t("prorated", { amount: price, plan: plans.planName(nextPlan.id) })}
        </p>
      )}
      {upgradeFailed && <p role="alert" className="mt-2 text-right text-xs text-red-600 dark:text-red-400">{t("checkoutFailed")}</p>}
    </section>
  );
}

/** A link that can't be clipped as it is, and what to do instead. */
function LengthProblemAlert({ problem }: { problem: LengthProblem }) {
  const t = useTranslations("home.lengthErrors");
  const platform = "platform" in problem && problem.platform ? problem.platform : t("thePlatform");
  const key = problem.kind === "live"
    ? problem.videosUrl ? "liveChannel" : problem.upcoming ? "upcoming" : "live"
    : problem.kind;
  return (
    <Alert role="alert" data-testid="length-error" data-kind={key} className="mt-4">
      <AlertIcon className="h-4 w-4" />
      <AlertDescription className="text-sm">
        <p className="font-medium text-foreground">
          {problem.kind === "tooLongNoRange" ? t("tooLongNoRange.title", { minutes: problem.minutes }) : t(`${key}.title`, { platform })}
        </p>
        <p className="mt-1 text-muted-foreground">{t(`${key}.body`, { platform })}</p>
        {problem.kind === "live" && problem.videosUrl && (
          <a
            href={problem.videosUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="mt-2 inline-flex items-center gap-1 font-medium text-foreground underline-offset-4 hover:underline"
          >
            {t("liveChannel.open", { platform })} <ArrowRightIcon className="size-3.5" />
          </a>
        )}
      </AlertDescription>
    </Alert>
  );
}

/** Back from checkout with the link that sent them there: waiting for the plan, then ready to clip it whole. */
function ResumeBanner({ state, pending, coversWhole, onDismiss }: {
  state: "waiting" | "ready" | "pending";
  pending: PendingGeneration;
  /** The plan now takes the whole video; otherwise the part picker below takes over. */
  coversWhole: boolean;
  onDismiss: () => void;
}) {
  const t = useTranslations("home.resume");
  const plans = useBillingPlanText();
  const values = {
    plan: plans.planName(pending.plan),
    runtime: pending.durationSeconds ? plans.formatRuntime(pending.durationSeconds) : "",
    file: pending.fileName ?? "",
  };
  const body = state === "ready"
    ? pending.live ? t("readyLive", values)
      : pending.url ? (coversWhole && pending.durationSeconds ? t("readyLink", values) : t("readyLinkNoRuntime", values)) : t("readyUpload", values)
    : state === "waiting" ? t("waitingBody", values) : t("pendingBody", values);
  return (
    <div role="status" data-testid="resume-banner" data-state={state} className="mt-4 flex items-start gap-3 rounded-2xl bg-card shadow-surface p-4">
      {state === "waiting"
        ? <LoadingIcon className="mt-0.5 size-4 shrink-0 animate-spin text-muted-foreground" />
        : <CheckIcon className="mt-0.5 size-4 shrink-0 text-brand" />}
      <div className="min-w-0 flex-1 text-sm">
        <p className="font-medium">{state === "ready" ? t("readyTitle", values) : state === "waiting" ? t("waitingTitle", values) : t("pendingTitle", values)}</p>
        <p className="mt-0.5 text-muted-foreground">{body}</p>
      </div>
      <button type="button" onClick={onDismiss} className="rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-foreground" aria-label={t("dismiss")}>
        <CloseIcon className="size-4" />
      </button>
    </div>
  );
}

/** The empty link field: the prompt, the sites it takes links from, then the other way in. A native placeholder is text only. */
function LinkPlaceholder({ text, upload }: { text: string; upload: string }) {
  return (
    <span aria-hidden className="pointer-events-none col-start-1 row-start-1 flex min-w-0 items-center gap-1">
      <span className="mr-1.5 truncate text-base text-muted-foreground">{text}</span>
      <YouTubeSmallIcon size={14} href={null} />
      <VideoSourceIcon source="twitch" className="size-4 text-[#9146ff]" aria-hidden />
      <VideoSourceIcon source="kick" className="size-3.5 text-foreground" aria-hidden />
      {/* Points at the Upload button at the end of the line; a phone has no room for it. */}
      <span className="ml-1.5 flex min-w-0 items-center gap-1.5 text-base text-muted-foreground max-sm:hidden">
        <span className="truncate">{upload}</span><ArrowRightIcon className="size-4 shrink-0" />
      </span>
    </span>
  );
}

/** Ties a detail row to the source above it, like a branch: down from the start of the link, then across to this row's icon. */
function SourceBranch({ continues = false }: { continues?: boolean }) {
  return (
    <span aria-hidden className="pointer-events-none absolute inset-y-0 left-6 sm:left-7">
      {continues && <span className="absolute inset-y-0 left-0 w-px bg-branch" />}
      <span className="absolute -top-3 left-0 h-[2.125rem] w-[1.375rem] rounded-bl-lg border-b border-l border-branch" />
    </span>
  );
}

function Chip({ active, className, children, ...props }: React.ComponentProps<"button"> & { active?: boolean }) {
  return (
    <button
      type="button"
      className={cn(
        "inline-flex h-9 min-w-9 items-center justify-center gap-1.5 rounded-md px-2.5 text-[13px] font-medium text-muted-foreground transition-colors hover:bg-foreground/[0.06] hover:text-foreground active:bg-foreground/10 disabled:pointer-events-none disabled:opacity-50 data-[state=open]:bg-foreground/[0.08] data-[state=open]:text-foreground",
        active && "bg-foreground/[0.08] text-foreground",
        className,
      )}
      {...props}
    >
      {children}
    </button>
  );
}

function CaptionPreview({ thumbnail, fontFamily, fontSize, color }: { thumbnail: string | null; fontFamily: string; fontSize: number; color: string }) {
  const t = useTranslations("home");
  return (
    <div className="relative mx-auto aspect-[9/16] w-full overflow-hidden rounded-xl bg-stone-800 shadow-inner">
      {thumbnail ? (
        <div className="absolute inset-0 scale-110 bg-cover bg-center blur-[2px]" style={{ backgroundImage: `url(${thumbnail})` }} />
      ) : (
        <div className="absolute inset-0 bg-[radial-gradient(circle_at_50%_30%,oklch(0.55_0.008_260),oklch(0.22_0.005_260))]" />
      )}
      <div className="absolute inset-x-0 top-0 h-1/3 bg-gradient-to-b from-black/40 to-transparent" />
      <p className="absolute inset-x-2 top-[10%] text-center text-[10px] font-bold leading-tight text-white drop-shadow">{t("previewHook")}</p>
      <p
        className="absolute inset-x-2 top-[72%] text-center font-bold leading-snug"
        style={{
          color,
          fontFamily: `'${fontFamily}', system-ui, sans-serif`,
          fontSize: `${Math.max(Math.min(fontSize * 0.5, 18), 10)}px`,
          textShadow: "0 2px 6px rgba(0,0,0,0.8), 0 0 2px rgba(0,0,0,0.9)",
        }}
      >
        {t("previewCaptions")}
      </p>
    </div>
  );
}

function FramingGlyph({ kind }: { kind: OutputFormat }) {
  return (
    <span className="flex h-12 items-center justify-center rounded-lg bg-muted" aria-hidden>
      {kind === "original" ? (
        <span className="h-6 w-10 rounded-[3px] border-2 border-foreground/70" />
      ) : kind === "vertical_fit" ? (
        <span className="flex h-9 w-5 items-center rounded-[3px] border-2 border-foreground/70"><span className="h-3 w-full bg-foreground/30" /></span>
      ) : kind === "vertical_split" ? (
        <span className="flex h-9 w-5 flex-col gap-0.5 rounded-[3px] border-2 border-foreground/70 p-0.5"><span className="flex-1 rounded-[1px] bg-foreground/30" /><span className="flex-1 rounded-[1px] bg-foreground/30" /></span>
      ) : (
        <span className="relative flex h-9 w-5 items-center justify-center rounded-[3px] border-2 border-foreground/70">
          <span className={cn("size-2 rounded-full bg-brand", kind === "vertical_pan" && "motion-safe:animate-[pulse_1.4s_ease-in-out_infinite]")} />
        </span>
      )}
    </span>
  );
}

function PlanStatusNudge({
  state,
  onUpgrade,
}: {
  state: NonNullable<ReturnType<typeof getUpgradeState>>;
  onUpgrade: (reason: UpgradeReason) => void;
}) {
  const t = useTranslations("home");
  const tCommon = useTranslations("common");
  const { formatMinutes } = useBillingPlanText();
  const { nextPlan, resetsOn } = state;
  const refreshes = resetsOn ? t("nudge.refreshesOn", { date: resetsOn }) : t("nudge.refreshesNext");
  const nextPlanName = nextPlan ? tCommon(`plans.${billingPlanMessageKey(nextPlan.id)}`) : "";

  if (state.needsPayment) return null;

  if (!state.isPaid) {
    const entry = getPublicBillingPlans()[0];
    return (
      <StartPlanCard
        description={entry ? t("nudge.startDescription", { price: `$${entry.priceMonthly}`, length: formatMinutes(entry.minuteLimit) }) : undefined}
        onStart={() => onUpgrade({ kind: "start" })}
      />
    );
  }

  if (state.atLimit) {
    return (
      <UpgradeNudge
        className="mt-6"
        title={state.limit ? t("nudge.limitTitle", { length: formatMinutes(state.limit) }) : t("nudge.limitTitleAll")}
        description={nextPlan ? t("nudge.limitWithPlan", { refreshes, plan: nextPlanName, limit: formatMinutes(nextPlan.minuteLimit) }) : state.managedByAppStore ? t("nudge.limitAppStore", { refreshes }) : refreshes}
        action={nextPlan ? t("nudge.getPlan", { plan: nextPlanName }) : undefined}
        onAction={nextPlan ? () => onUpgrade({ kind: "limit" }) : undefined}
      />
    );
  }

  if (state.nearLimit && state.remaining !== null) {
    return (
      <UpgradeNudge
        className="mt-6"
        title={t("nudge.remaining", { count: state.remaining })}
        description={nextPlan ? t("nudge.nearWithPlan", { refreshes, plan: nextPlanName, limit: formatMinutes(nextPlan.minuteLimit) }) : refreshes}
        action={nextPlan ? t("nudge.upgrade") : undefined}
        onAction={nextPlan ? () => onUpgrade({ kind: "explore" }) : undefined}
      />
    );
  }

  return null;
}

/**
 * The same row in a team workspace, where the plan is the team's: the owner is sent to
 * team settings, everyone else is told who can help. No solo plan is offered here.
 */
function TeamStatusNudge({
  state,
  billing,
  teamRole,
}: {
  state: NonNullable<ReturnType<typeof getUpgradeState>>;
  billing: BillingSummary;
  teamRole: TeamRole | null;
}) {
  const t = useTranslations("home");
  const tCommon = useTranslations("common");
  const router = useRouter();
  const { formatMinutes } = useBillingPlanText();
  const refreshes = state.resetsOn ? t("nudge.refreshesOn", { date: state.resetsOn }) : t("nudge.refreshesNext");
  // Only the owner starts the plan or adds seats. Until the role has loaded, keep the link.
  const ownerAction = teamRole === null || teamRole === "owner" ? () => router.push("/settings/team") : undefined;

  if (state.needsPayment) return null;

  if (!state.isPaid) {
    return (
      <UpgradeNudge
        className="mt-6"
        title={t("nudge.teamStartTitle", { team: billing.team_name || tCommon("plans.team") })}
        description={ownerAction ? t("nudge.teamStartOwner") : t("nudge.teamStartMember")}
        action={ownerAction ? t("nudge.teamSettings") : undefined}
        onAction={ownerAction}
      />
    );
  }

  const allowance = workspaceAllowance(billing);
  if (allowance.paused) {
    return <UpgradeNudge className="mt-6" title={t("nudge.memberPausedTitle")} description={t("nudge.memberPausedBody")} />;
  }

  if (state.atLimit) {
    return (
      <UpgradeNudge
        className="mt-6"
        title={state.limit ? t("nudge.limitTitle", { length: formatMinutes(state.limit) }) : t("nudge.limitTitleAll")}
        description={ownerAction ? t("nudge.teamLimitOwner", { refreshes }) : t("nudge.teamLimitMember", { refreshes })}
        action={ownerAction ? t("nudge.manageSeats") : undefined}
        onAction={ownerAction}
      />
    );
  }

  if (billing.member_limit_reached && allowance.memberLimit !== null) {
    return (
      <UpgradeNudge
        className="mt-6"
        title={t("nudge.memberLimitTitle", { limit: allowance.memberLimit })}
        description={t("nudge.memberLimitBody", { refreshes })}
      />
    );
  }

  if (allowance.low && allowance.left !== null && allowance.left > 0) {
    return (
      <UpgradeNudge
        className="mt-6"
        title={t("nudge.remaining", { count: allowance.left })}
        description={allowance.binding === "member" && allowance.memberLimit !== null ? t("nudge.memberNearBody", { refreshes, limit: allowance.memberLimit }) : refreshes}
      />
    );
  }

  return null;
}

const START_PERKS = ["ai", "captions", "formats"] as const;
const START_MEDIA = { poster: "/billing/start-plan.webp", webm: "/billing/start-plan.webm", mp4: "/billing/start-plan.mp4" };

/** The rendered loop; reduced motion keeps the poster still. */
function StartPlanVideo({ className }: { className?: string }) {
  return (
    <video
      className={className}
      poster={START_MEDIA.poster}
      autoPlay
      loop
      muted
      playsInline
      preload="metadata"
      aria-hidden
      ref={(node) => { if (node && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) node.pause(); }}
    >
      <source src={START_MEDIA.webm} type="video/webm" />
      <source src={START_MEDIA.mp4} type="video/mp4" />
    </video>
  );
}

/** What a free account sees above the composer: what a plan gets them, and the way in. */
function StartPlanCard({ description, onStart }: { description?: string; onStart: () => void }) {
  const t = useTranslations("home");
  return (
    <div className="relative isolate mt-6">
      <div
        aria-hidden
        className="pointer-events-none absolute -inset-0.5 -z-10 rounded-[1.1rem] bg-[linear-gradient(100deg,#a1a1aa,#fafafa,#71717a,#d4d4d8,#a1a1aa)] bg-[length:300%_100%] opacity-60 blur-xl animate-[start-plan-glow_9s_ease-in-out_infinite_alternate] motion-reduce:animate-none dark:opacity-45"
      />
      <section data-testid="start-plan-card" className="relative overflow-hidden rounded-2xl bg-neutral-950 text-white">
        {/* The render fades into the card: no edge between picture and text. */}
        <div className="relative h-44 [mask-image:linear-gradient(to_bottom,black_55%,transparent)] sm:absolute sm:inset-y-0 sm:left-0 sm:h-auto sm:w-[19rem] sm:[mask-image:linear-gradient(to_right,black_50%,transparent)]">
          <StartPlanVideo className="absolute inset-0 size-full object-cover grayscale" />
        </div>
        <div aria-hidden className="absolute inset-0 bg-[radial-gradient(ellipse_at_top_right,rgba(255,255,255,0.12),transparent_55%)]" />
        <div className="relative min-w-0 p-5 pt-1 sm:py-6 sm:pl-[16.5rem] sm:pr-6">
          <h2 className="font-display text-xl font-bold tracking-tight">{t("nudge.startTitle")}</h2>
          {description && <p className="mt-1 text-sm text-white/65">{description}</p>}
          <ul className="mt-4 space-y-1.5">
            {START_PERKS.map((perk) => (
              <li key={perk} className="flex items-start gap-2 text-sm text-white/90">
                <CheckIcon className="mt-0.5 size-3.5 shrink-0 text-white" />
                {t(`nudge.startPerks.${perk}`)}
              </li>
            ))}
          </ul>
          <div className="mt-5 flex flex-wrap items-center gap-x-4 gap-y-2">
            <Button type="button" onClick={onStart} className="rounded-full bg-white px-5 text-black hover:bg-white/90">
              {t("nudge.startAction")}
              <ArrowRightIcon className="size-4" />
            </Button>
            <span className="text-xs text-white/50">{t("nudge.startFootnote")}</span>
          </div>
        </div>
      </section>
    </div>
  );
}
