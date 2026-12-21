export const FPS = 30;
export const BPM = 150;
export const BEAT_FRAMES = 12; // 0.40s exact at 30fps
export const BAR_FRAMES = 48; // 1.60s exact at 30fps
export const TOTAL_FRAMES = 720; // 24.00s exact (15 bars)
export const WIDTH = 1080;
export const HEIGHT = 1920;

export const COLORS = {
  bg: "#07070A",
  bgElevated: "#111116",
  brand: "#FF5C1A", // SupoClip ember orange (oklch(0.64 0.2 38))
  brandBright: "#FF9838",
  brandGlow: "rgba(255, 92, 26, 0.55)",
  white: "#FAFAFA",
  muted: "#8E93A2",
  opusBg: "#13161E",
  opusMuted: "#64748B",
  danger: "#EF4444",
  success: "#22C55E",
};

export interface VsRound {
  index: number;
  category: string;
  opusLabel: string;
  opusSub: string;
  supoLabel: string;
  supoSub: string;
  badge: string;
}

export const ROUNDS: VsRound[] = [
  {
    index: 1,
    category: "SELF-HOSTING",
    opusLabel: "CLOUD ONLY",
    opusSub: "Their servers. Their rules.",
    supoLabel: "YOUR HARDWARE",
    supoSub: "docker-compose up -d",
    badge: "FULL CONTROL",
  },
  {
    index: 2,
    category: "WATERMARKS",
    opusLabel: "WATERMARKED",
    opusSub: "Free exports branded.",
    supoLabel: "ZERO WATERMARKS",
    supoSub: "Not even in the render code.",
    badge: "100% CLEAN",
  },
  {
    index: 3,
    category: "SOURCE CODE",
    opusLabel: "BLACK BOX",
    opusSub: "Closed & proprietary.",
    supoLabel: "OPEN SOURCE",
    supoSub: "Inspect, fork, modify on GitHub.",
    badge: "TRANSPARENT",
  },
  {
    index: 4,
    category: "AI MODELS",
    opusLabel: "LOCKED STACK",
    opusSub: "No model choice.",
    supoLabel: "ANY MODEL",
    supoSub: "GPT · Claude · Gemini · Local Ollama",
    badge: "BYO LLM",
  },
  {
    index: 5,
    category: "LIMITS & COST",
    opusLabel: "METERED CREDITS",
    opusSub: "Pay per minute forever.",
    supoLabel: "$0 SELF-HOSTED",
    supoSub: "No plan caps. Or hosted $9.99/mo.",
    badge: "UNLIMITED",
  },
  {
    index: 6,
    category: "AUTOMATION",
    opusLabel: "MANUAL CLICKS",
    opusSub: "Stuck in a web dashboard.",
    supoLabel: "API + MCP SERVER",
    supoSub: "Clip straight from Claude & Cursor.",
    badge: "AGENT-READY",
  },
  {
    index: 7,
    category: "PLATFORMS",
    opusLabel: "BROWSER TAB",
    opusSub: "Web app only.",
    supoLabel: "EVERYWHERE",
    supoSub: "Web · Desktop · iOS · Docker",
    badge: "ALL DEVICES",
  },
];
