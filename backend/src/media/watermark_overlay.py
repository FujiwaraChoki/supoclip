"""Watermark normalization and FFmpeg overlay graph helpers for clipping campaigns."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

VALID_WATERMARK_POSITIONS = (
    "top-left",
    "top-right",
    "bottom-left",
    "bottom-right",
    "top-center",
    "bottom-center",
)

DEFAULT_WATERMARK_POSITION = "top-right"
DEFAULT_WATERMARK_OPACITY = 0.85
DEFAULT_WATERMARK_SCALE_PCT = 0.16
DEFAULT_WATERMARK_MARGIN_X = 48
DEFAULT_WATERMARK_MARGIN_Y = 64

MIN_WATERMARK_OPACITY = 0.05
MAX_WATERMARK_OPACITY = 1.0
MIN_WATERMARK_SCALE_PCT = 0.04
MAX_WATERMARK_SCALE_PCT = 0.50
MIN_WATERMARK_MARGIN = 0
MAX_WATERMARK_MARGIN = 400


def _clamp_float(value: Any, default: float, minimum: float, maximum: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if parsed != parsed:  # NaN check
        return default
    return max(minimum, min(maximum, parsed))


def _clamp_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, parsed))


def normalize_watermark_config(raw: Mapping[str, Any] | None) -> Optional[Dict[str, Any]]:
    """Validate and normalize a persisted or request watermark configuration."""
    if not isinstance(raw, Mapping):
        return None
    logo_path = raw.get("logo_path") or raw.get("path")
    if not isinstance(logo_path, str) or not logo_path.strip():
        return None

    position = str(raw.get("position") or DEFAULT_WATERMARK_POSITION).strip().lower()
    if position not in VALID_WATERMARK_POSITIONS:
        position = DEFAULT_WATERMARK_POSITION

    normalized: Dict[str, Any] = {
        "logo_path": logo_path.strip(),
        "position": position,
        "opacity": round(
            _clamp_float(
                raw.get("opacity"),
                DEFAULT_WATERMARK_OPACITY,
                MIN_WATERMARK_OPACITY,
                MAX_WATERMARK_OPACITY,
            ),
            3,
        ),
        "scale_pct": round(
            _clamp_float(
                raw.get("scale_pct"),
                DEFAULT_WATERMARK_SCALE_PCT,
                MIN_WATERMARK_SCALE_PCT,
                MAX_WATERMARK_SCALE_PCT,
            ),
            4,
        ),
        "margin_x": _clamp_int(
            raw.get("margin_x"),
            DEFAULT_WATERMARK_MARGIN_X,
            MIN_WATERMARK_MARGIN,
            MAX_WATERMARK_MARGIN,
        ),
        "margin_y": _clamp_int(
            raw.get("margin_y"),
            DEFAULT_WATERMARK_MARGIN_Y,
            MIN_WATERMARK_MARGIN,
            MAX_WATERMARK_MARGIN,
        ),
    }
    if raw.get("campaign_id"):
        normalized["campaign_id"] = str(raw["campaign_id"])
    if raw.get("campaign_name"):
        normalized["campaign_name"] = str(raw["campaign_name"])[:100]
    return normalized


def resolve_watermark_overlay(
    watermark: Mapping[str, Any] | None,
    *,
    local_path_resolver: Optional[Callable[[str], Path]] = None,
) -> Optional[Dict[str, Any]]:
    """Resolve a watermark config into a render-ready dict with an existing local ``path``."""
    normalized = normalize_watermark_config(watermark)
    if normalized is None:
        return None

    ref = normalized["logo_path"]
    if local_path_resolver is not None:
        resolved = local_path_resolver(ref)
    else:
        resolved = Path(ref)

    if not resolved.is_file():
        return None

    return {**normalized, "path": resolved}


def watermark_input_args(overlay: Mapping[str, Any] | None) -> List[str]:
    """Return ffmpeg input arguments for an active watermark overlay."""
    if not overlay or not overlay.get("path"):
        return []
    return ["-i", str(overlay["path"])]


def watermark_overlay_graph(
    base_label: str,
    overlay: Mapping[str, Any],
    width: int,
    height: int,
    input_index: int = 1,
) -> Tuple[str, str]:
    """Build an FFmpeg filter graph fragment that composites the watermark logo.

    Returns ``(graph_fragment, output_label)`` without leading or trailing semicolons.
    """
    safe_width = max(16, int(width))
    scale_pct = _clamp_float(
        overlay.get("scale_pct"),
        DEFAULT_WATERMARK_SCALE_PCT,
        MIN_WATERMARK_SCALE_PCT,
        MAX_WATERMARK_SCALE_PCT,
    )
    opacity = _clamp_float(
        overlay.get("opacity"),
        DEFAULT_WATERMARK_OPACITY,
        MIN_WATERMARK_OPACITY,
        MAX_WATERMARK_OPACITY,
    )
    position = str(overlay.get("position") or DEFAULT_WATERMARK_POSITION).lower()
    if position not in VALID_WATERMARK_POSITIONS:
        position = DEFAULT_WATERMARK_POSITION

    # Margins are specified against a 1080px-wide canvas and scale proportionally.
    ratio = safe_width / 1080.0
    mx = max(0, round(_clamp_int(overlay.get("margin_x"), DEFAULT_WATERMARK_MARGIN_X, MIN_WATERMARK_MARGIN, MAX_WATERMARK_MARGIN) * ratio))
    my = max(0, round(_clamp_int(overlay.get("margin_y"), DEFAULT_WATERMARK_MARGIN_Y, MIN_WATERMARK_MARGIN, MAX_WATERMARK_MARGIN) * ratio))

    target_w = max(2, min(safe_width - 8, round((safe_width * scale_pct) / 2) * 2))

    # Keep aspect ratio cleanly and preserve alpha channel for transparent PNG/WebP logos.
    wm_filters = [
        f"scale={target_w}:-1:flags=lanczos",
        "setsar=1",
        "format=rgba",
    ]
    if opacity < 0.999:
        wm_filters.append(f"colorchannelmixer=aa={opacity:.3f}")

    coords = {
        "top-left": f"{mx}:{my}",
        "top-right": f"W-w-{mx}:{my}",
        "bottom-left": f"{mx}:H-h-{my}",
        "bottom-right": f"W-w-{mx}:H-h-{my}",
        "top-center": f"(W-w)/2:{my}",
        "bottom-center": f"(W-w)/2:H-h-{my}",
    }[position]

    wm_label = "[wm_scaled]"
    out_label = "[withwm]"
    parts = [
        f"[{input_index}:v]{','.join(wm_filters)}{wm_label}",
        f"{base_label}{wm_label}overlay={coords}:format=auto{out_label}",
    ]
    return ";".join(parts), out_label
