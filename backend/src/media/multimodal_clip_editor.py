"""Multimodal clip boundary, grounded hook-title & virality editor (Qwen4-35B-A3B).

Unlike the text-only passes in ``src/ai.py``, this module samples visual
keyframes from the video alongside the candidate's numbered opening/closing
sentences and audio energy profile, then queries an OpenAI-compatible
multimodal endpoint (such as a local or remote ``Qwen4-35B-A3B`` server with
SupoClip's fine-tuned LoRA adapter).

Configured via environment variables:
  - ``MULTIMODAL_CLIP_MODEL_URL``: Base URL (e.g. ``http://127.0.0.1:8089``)
  - ``MULTIMODAL_CLIP_MODEL``: Model name (default ``qwen4-35b-a3b``)
  - ``MULTIMODAL_CLIP_MODEL_API_KEY``: Optional bearer token

When ``MULTIMODAL_CLIP_MODEL_URL`` is unset or a request fails, callers cleanly
fall back to the existing text-only pipeline without breaking generation.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any, Dict, List, Optional, Sequence, Tuple
import urllib.request

import cv2
import numpy as np

from .common import logger

MULTIMODAL_URL_ENV = "MULTIMODAL_CLIP_MODEL_URL"
MULTIMODAL_MODEL_ENV = "MULTIMODAL_CLIP_MODEL"
MULTIMODAL_KEY_ENV = "MULTIMODAL_CLIP_MODEL_API_KEY"

VALID_OPENING_PROBLEMS = frozenset({
    "none", "answers_unseen_line", "unnamed_reference",
    "continues_earlier_point", "leftover", "mid_sentence", "visual_cut_mismatch",
})
VALID_CLOSING_PROBLEMS = frozenset({
    "none", "unanswered_question", "missing_payoff",
    "next_topic", "fragment", "visual_payoff_cut",
})

MULTIMODAL_EDITOR_SYSTEM_PROMPT = """You are a senior short-form vertical video editor reviewing a candidate clip.
You can SEE evenly-spaced keyframes from the clip AND READ its numbered OPENING and CLOSING sentences (with normalized audio energy 0.0-1.0 per sentence).

Return ONLY valid compact JSON (no markdown fences, no commentary) with this exact schema:
{
  "opening_problem": "none" | "answers_unseen_line" | "unnamed_reference" | "continues_earlier_point" | "leftover" | "mid_sentence" | "visual_cut_mismatch",
  "closing_problem": "none" | "unanswered_question" | "missing_payoff" | "next_topic" | "fragment" | "visual_payoff_cut",
  "opening_id": <int id from OPENING list>,
  "closing_id": <int id from CLOSING list>,
  "hook_title": "<3-7 word punchy hook grounded strictly in BOTH speech AND what is visibly on screen>",
  "virality_score": <int 0..100>,
  "visual_grounding_ok": <true|false>,
  "publish_ready": <true|false>,
  "reason": "<one concise sentence explaining the editorial verdict>"
}

Rules:
- Fix opening/closing edges using ONLY sentence ids present in the OPENING and CLOSING lists. Make the smallest change needed so the clip stands alone and lands its payoff (including visual reveals shown on screen).
- Never invent visual details that are not visible in the keyframes or spoken in the clip.
- hook_title must match what the viewer actually sees in the opening seconds (no clickbait describing off-screen things).
- virality_score: 80-95 = strong standalone hook + clear visual/verbal payoff; 50-79 = usable with minor setup; <50 = weak filler or contextless."""


@dataclass(frozen=True)
class MultimodalClipVerdict:
    opening_id: int
    closing_id: int
    opening_problem: str
    closing_problem: str
    hook_title: str
    virality_score: int
    visual_grounding_ok: bool
    publish_ready: bool
    reason: str


def multimodal_clip_editor_url() -> Optional[str]:
    url = os.environ.get(MULTIMODAL_URL_ENV, "").strip()
    return url.rstrip("/") if url else None


def multimodal_clip_editor_enabled() -> bool:
    return multimodal_clip_editor_url() is not None


def extract_clip_keyframes_b64(
    video_path: Path,
    start_sec: float,
    end_sec: float,
    *,
    num_frames: int = 4,
    max_width: int = 448,
) -> List[Tuple[float, str]]:
    """Extract evenly-spaced JPEG keyframes between start_sec and end_sec as base64 strings."""
    if end_sec <= start_sec or not Path(video_path).is_file():
        return []
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []
    fracs = np.linspace(0.08, 0.92, max(1, num_frames))
    results: List[Tuple[float, str]] = []
    try:
        for frac in fracs:
            t = start_sec + (end_sec - start_sec) * float(frac)
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, t) * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            h, w = frame.shape[:2]
            if w > max_width:
                nh = max(28, int(round(h * (max_width / w))) // 28 * 28)
                frame = cv2.resize(frame, (max_width, nh), interpolation=cv2.INTER_AREA)
            ok_enc, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
            if ok_enc:
                results.append((round(t, 2), base64.b64encode(buf.tobytes()).decode("ascii")))
    finally:
        cap.release()
    return results


def build_multimodal_clip_prompt(
    *,
    title: str,
    about: str,
    opening: Sequence[Dict[str, Any]],
    closing: Sequence[Dict[str, Any]],
    first_id: int,
    last_id: int,
    keyframe_times: Sequence[float],
    mean_energy: Optional[float] = None,
    peak_energy: Optional[float] = None,
) -> str:
    """Format the multimodal review prompt mirroring ``ai.build_clip_edge_prompt``."""
    def fmt_list(items: Sequence[Dict[str, Any]]) -> str:
        lines = []
        for s in items:
            mark = " (in clip)" if s.get("in_clip") else ""
            spk = f"[{s['speaker']}] " if s.get("speaker") else ""
            en = f" [energy={s['energy']:.2f}]" if s.get("energy") is not None else ""
            lines.append(f"#{s['id']}{mark} {spk}{s['text']}{en}")
        return "\n".join(lines)

    meta = []
    if title:
        meta.append(f"Current hook title: {title}")
    if about:
        meta.append(f"Why picked: {about}")
    if keyframe_times:
        meta.append("Keyframes shown (in chronological order): " + ", ".join(f"{t:.1f}s" for t in keyframe_times))
    if mean_energy is not None and peak_energy is not None:
        meta.append(f"Clip audio dynamics: mean_energy={mean_energy:.2f}, peak_energy={peak_energy:.2f}")

    return (
        "\n".join(meta)
        + f"\n\nOPENING sentences (current opening: #{first_id}):\n{fmt_list(opening)}"
        + f"\n\nCLOSING sentences (current closing: #{last_id}):\n{fmt_list(closing)}"
        + "\n\nReview the visuals and transcript above and return ONLY the JSON verdict."
    )


def parse_multimodal_verdict(
    raw_text: str,
    valid_opening_ids: Sequence[int],
    valid_closing_ids: Sequence[int],
    default_first: int,
    default_last: int,
) -> Optional[MultimodalClipVerdict]:
    """Strictly parse and validate a model JSON verdict against allowed sentence ids."""
    text = re.sub(r"<think>.*?</think>", "", raw_text or "", flags=re.DOTALL).strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    snippet = text[start : end + 1]
    try:
        data = json.loads(snippet)
    except json.JSONDecodeError:
        try:
            data = json.loads(re.sub(r",\s*([}\]])", r"\1", snippet))
        except json.JSONDecodeError:
            return None

    open_set = set(int(x) for x in valid_opening_ids)
    close_set = set(int(x) for x in valid_closing_ids)
    try:
        o_id = int(data.get("opening_id", default_first))
        c_id = int(data.get("closing_id", default_last))
    except (TypeError, ValueError):
        return None
    if o_id not in open_set or c_id not in close_set or c_id < o_id:
        return None

    o_prob = str(data.get("opening_problem", "none")).strip().lower()
    if o_prob not in VALID_OPENING_PROBLEMS:
        o_prob = "none"
    c_prob = str(data.get("closing_problem", "none")).strip().lower()
    if c_prob not in VALID_CLOSING_PROBLEMS:
        c_prob = "none"

    hook = str(data.get("hook_title", "")).strip()
    hook = re.sub(r"\s+", " ", hook)[:90]
    try:
        score = int(round(float(data.get("virality_score", 60))))
    except (TypeError, ValueError):
        score = 60
    score = max(0, min(100, score))

    return MultimodalClipVerdict(
        opening_id=o_id,
        closing_id=c_id,
        opening_problem=o_prob,
        closing_problem=c_prob,
        hook_title=hook,
        virality_score=score,
        visual_grounding_ok=bool(data.get("visual_grounding_ok", True)),
        publish_ready=bool(data.get("publish_ready", score >= 70)),
        reason=str(data.get("reason", "")).strip()[:240],
    )


def review_clip_multimodal(
    *,
    video_path: Optional[Path] = None,
    keyframes_b64: Optional[Sequence[Tuple[float, str]]] = None,
    start_sec: float = 0.0,
    end_sec: float = 0.0,
    title: str = "",
    about: str = "",
    opening: Sequence[Dict[str, Any]],
    closing: Sequence[Dict[str, Any]],
    first_id: int,
    last_id: int,
    mean_energy: Optional[float] = None,
    peak_energy: Optional[float] = None,
    api_url: Optional[str] = None,
    model_name: Optional[str] = None,
    timeout_seconds: int = 60,
) -> Optional[MultimodalClipVerdict]:
    """Call the configured multimodal clip editor (Qwen4-35B-A3B) and return a parsed verdict."""
    base_url = (api_url or multimodal_clip_editor_url() or "").rstrip("/")
    if not base_url:
        return None
    model = model_name or os.environ.get(MULTIMODAL_MODEL_ENV, "qwen4-35b-a3b").strip() or "qwen4-35b-a3b"
    api_key = os.environ.get(MULTIMODAL_KEY_ENV, "").strip()

    kfs = list(keyframes_b64) if keyframes_b64 is not None else (
        extract_clip_keyframes_b64(video_path, start_sec, end_sec) if video_path else []
    )
    prompt = build_multimodal_clip_prompt(
        title=title,
        about=about,
        opening=opening,
        closing=closing,
        first_id=first_id,
        last_id=last_id,
        keyframe_times=[t for t, _ in kfs],
        mean_energy=mean_energy,
        peak_energy=peak_energy,
    )

    content: List[Dict[str, Any]] = [
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
        for _, b64 in kfs
    ]
    content.append({"type": "text", "text": prompt})

    payload = {
        "model": model,
        "temperature": 0.0,
        "max_tokens": 280,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {"role": "system", "content": MULTIMODAL_EDITOR_SYSTEM_PROMPT},
            {"role": "user", "content": content},
        ],
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(
        f"{base_url}/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        raw_text = body["choices"][0]["message"]["content"] or ""
    except Exception as exc:
        logger.warning("Multimodal clip review failed (%s); falling back to text pipeline", type(exc).__name__)
        return None

    return parse_multimodal_verdict(
        raw_text,
        [s["id"] for s in opening],
        [s["id"] for s in closing],
        first_id,
        last_id,
    )
