"""Video utils helpers for the video pipeline."""

import os
import re
from dataclasses import dataclass, field, replace

from .brand_logo import LogoOverlay
from .clip_source_map import (
    save_clip_broll,
    save_clip_caption_settings,
    save_clip_vertical_layout,
)
from .context_pool import ContextPool
from .media import clip_checks, framing_report
from .media.common import (
    Any,
    Dict,
    HOOK_TITLE_MIN_SECONDS,
    List,
    OUTPUT_FPS,
    Optional,
    Path,
    TRANSCRIPT_CACHE_SCHEMA_VERSION,
    ThreadPoolExecutor,
    Tuple,
    VALID_OUTPUT_FORMATS,
    aai,
    annotate_caption_words,
    get_config,
    get_template,
    json,
    logger,
    normalize_source_ranges,
    normalize_token,
    save_clip_source_ranges,
    shutil,
    subprocess,
    tempfile,
    time,
    uuid,
)
from .media.ffmpeg import (
    NO_CHAPTERS,
    _range_inputs,
    audio_edge_fades,
    audio_stream_map_args,
    build_final_video_encode_args,
    build_layer_base_encode_args,
    build_ranges_audio_preamble,
    build_ranges_stitch_preamble,
    burn_ass_subtitles_ffmpeg,
    can_fuse_multi_range,
    clip_thumbnail_path,
    ffprobe_duration,
    ffprobe_video_size,
    fused_webp_thumbnail,
    optimize_filtergraph_string,
    render_source_ranges_ffmpeg,
    rendered_clip_duration,
    rendered_ranges_duration,
    resolve_ffmpeg_filter_threads,
    round_to_even,
    run_ffmpeg_command,
    select_audio_stream_index,
    short_side_scale_filter,
)
from .media.source_limits import (
    fit_within_1080p,
    probe_video_geometry,
    source_within_output_limits,
)
from .media.transcription import (
    _assemblyai_speech_models_value,
    _prepare_audio_for_transcription,
    cache_transcript_data,
    format_transcript_for_analysis,
    get_video_transcript,
    load_cached_transcript_data,
)
from .media.timeline import (
    build_clip_keep_ranges,
    build_clip_signal_summary,
    build_keep_ranges_from_source_ranges,
    clamp_keep_ranges_to_max_duration,
    extend_keep_ranges_to_sentence_boundary,
    get_absolute_words_in_range,
    get_transcript_text_in_range,
    get_words_for_keep_ranges,
    get_words_in_range,
    keep_ranges_transcript_text,
    parse_timestamp_to_seconds,
    seconds_to_mmss,
    snap_keep_ranges_to_sentence_start,
)
from .media.captions import (
    ass_font_name,
    ass_fonts_dir,
    build_assemblyai_ass_subtitles,
    get_safe_vertical_position,
    get_scaled_font_size,
)
from .media.render_ranges import (
    burned_hook_title,
    point_labels_for,
    resolve_render_ranges,
    segment_bounds,
)
from .media.reframing import (
    build_vertical_filter_plan,
    render_reframed_clip_ffmpeg,
)
from .media.fx_chain import FxRenderInput
from .media.render_ranges import RenderRanges
from .edit_fx.contracts import FxPlan
from .media.source_captions import band_through_full_height_crop
from .media.speaker_framing import build_clip_speaker_turns


_DEFAULT_RENDER_SOURCE_RANGES = render_source_ranges_ffmpeg
_DEFAULT_BUILD_VERTICAL_FILTER_PLAN = build_vertical_filter_plan
_DEFAULT_RENDER_REFRAMED_CLIP = render_reframed_clip_ffmpeg
_UNSET = object()


def create_optimized_clip(
    video_path: Path,
    start_time: float,
    end_time: float,
    output_path: Path,
    add_subtitles: bool = True,
    font_family: Optional[str] = None,
    font_size: Optional[int] = None,
    font_color: Optional[str] = None,
    caption_template: str = "default",
    output_format: str = "vertical",
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    hook_title: Optional[str] = None,
    extend_to_sentence: bool = True,
    layout_report: Optional[Dict[str, Any]] = None,
    broll_overlays: Optional[List[Dict[str, Any]]] = None,
    output_offsets: Optional[List[float]] = None,
    point_labels: Optional[List[Dict[str, Any]]] = None,
    fx: Optional["FxRenderInput"] = None,
    caption_override: Optional[Dict[str, Any]] = None,
    max_short_side: Optional[int] = None,
    normalize_copied_audio: bool = False,
    logo: Optional[LogoOverlay] = None,
) -> bool:
    """Create clip with optional subtitles. output_format: 'vertical' (9:16) or 'original' (keep source size).

    ``broll_overlays`` are stock cutaways (path, start, duration on the clip
    timeline) composited under the captions. If that render fails the clip is
    rendered without them; ``layout_report["broll_applied"]`` says which.

    ``output_offsets`` (one per kept range) fixes where each range starts on
    the clip timeline, for workflow clips with planned junction fades. The
    stitch, captions and speaker framing all follow them. Without them the
    renderer's default crossfades apply.

    ``point_labels`` are a recap's on-screen points ({"text", "start"} on the
    clip timeline), burned in with the captions.

    ``fx`` (dynamic edits) renders the clip through the fx chain with the
    fallback ladder full → full without B-roll → safe → none (FINAL §6.6);
    ``layout_report`` then receives ``fx_level``, ``applied_warp``,
    ``face_track`` and ``fx_plan`` (the plan as rendered). ``caption_override``
    (``words``, ``highlight_words``, ``position_y``, ``font_size``) replaces the
    transcript captions and their placement (the FX caption edit).

    ``logo`` is drawn over the finished picture. Unlike stock footage it is
    never dropped to save a render: a clip without its logo is a failed clip.
    """
    try:
        labels_kwargs = {"point_labels": point_labels} if point_labels else {}
        if keep_ranges:
            effective_keep_ranges = normalize_source_ranges(keep_ranges)
        else:
            effective_keep_ranges = [
                (max(start_time, start), min(end_time, end))
                for start, end in [(start_time, end_time)]
                if min(end_time, end) - max(start_time, start) > 0.05
            ]
        if extend_to_sentence:
            if not keep_ranges:
                # Only raw bounds are snapped; supplied ranges may carry
                # cleanup cuts or manual trims that must not be undone.
                effective_keep_ranges = snap_keep_ranges_to_sentence_start(
                    video_path, effective_keep_ranges,
                )
            effective_keep_ranges = extend_keep_ranges_to_sentence_boundary(
                video_path, effective_keep_ranges,
            )
            effective_keep_ranges = clamp_keep_ranges_to_max_duration(
                video_path, effective_keep_ranges,
            )
        duration = sum(end - start for start, end in effective_keep_ranges)
        if duration <= 0:
            logger.error(f"Invalid clip duration: {duration:.1f}s")
            return False
        if output_offsets is not None and len(output_offsets) != len(effective_keep_ranges):
            raise ValueError(
                f"{len(output_offsets)} output offsets for {len(effective_keep_ranges)} kept ranges"
            )
        # Planned offsets reach every consumer of the clip timeline; legacy
        # calls keep their original arguments.
        offsets_kwargs = {"output_offsets": output_offsets} if output_offsets is not None else {}

        keep_original = output_format == "original"
        logger.info(
            f"Creating clip: {start_time:.1f}s - {end_time:.1f}s ({duration:.1f}s) "
            f"subtitles={add_subtitles} template '{caption_template}' format={'original' if keep_original else 'vertical'}"
        )

        # Fast path: no subtitles + original = ffmpeg stream copy (no re-encoding).
        # Oversized or high-frame-rate sources fall through so the render caps them.
        if (
            not add_subtitles
            and not hook_title
            and not point_labels
            and not broll_overlays
            and not fx
            and not logo
            and keep_original
            and not normalize_copied_audio
            and len(effective_keep_ranges) == 1
            and (output_offsets is None or len(output_offsets) == 1)
            and extend_to_sentence
            and source_within_output_limits(video_path)
        ):
            fast_path_start, fast_path_end = effective_keep_ranges[0]
            result = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-ss", str(fast_path_start),
                    "-i", str(video_path),
                    *audio_stream_map_args(select_audio_stream_index(video_path)),
                    *NO_CHAPTERS,
                    "-t", str(fast_path_end - fast_path_start),
                    "-c", "copy",
                    "-movflags", "+faststart",
                    str(output_path),
                ],
                capture_output=True,
                text=True,
                timeout=300,
            )
            if result.returncode != 0:
                logger.error(f"ffmpeg stream copy failed: {result.stderr}")
                return False
            logger.info(f"Successfully created clip (stream copy): {output_path}")
            return True

        with tempfile.TemporaryDirectory(prefix="supoclip_render_") as temp_dir:
            temp_root = Path(temp_dir)
            source_clip_path = temp_root / "source.mp4"
            final_clip_path = temp_root / "final.mp4"
            temp_thumb_path = temp_root / "final.thumb.webp"
            ass_path = temp_root / "captions.ass"

            reframe_format = (
                output_format if output_format in VALID_OUTPUT_FORMATS else "vertical"
            )
            unpatched_render = (
                render_source_ranges_ffmpeg is _DEFAULT_RENDER_SOURCE_RANGES
                and build_vertical_filter_plan is _DEFAULT_BUILD_VERTICAL_FILTER_PLAN
                and render_reframed_clip_ffmpeg is _DEFAULT_RENDER_REFRAMED_CLIP
            )
            direct_format_ok = reframe_format in ("vertical", "vertical_fit", "original")
            direct_fleece_eligible = (
                fx is not None
                and unpatched_render
                and not broll_overlays
                and reframe_format in ("vertical", "vertical_fit")
                and (len(effective_keep_ranges) == 1 or can_fuse_multi_range(effective_keep_ranges))
                and _fleece_direct_candidate(
                    fx,
                    reframe_format=reframe_format,
                    point_labels=bool(point_labels),
                    video_path=video_path,
                    keep_ranges=effective_keep_ranges,
                    caption_override=caption_override,
                    hook_title=hook_title,
                )
            )
            direct_single_range = (
                unpatched_render
                and (fx is None or direct_fleece_eligible)
                and direct_format_ok
                and len(effective_keep_ranges) == 1
            )
            direct_multi_range = (
                unpatched_render
                and (fx is None or direct_fleece_eligible)
                and not broll_overlays
                and direct_format_ok
                and can_fuse_multi_range(effective_keep_ranges)
            )

            source_materialized = False
            picture_joins: Optional[List[float]] = None
            _fills_checked = False
            _cached_fills: list = []

            def picture_fills() -> list:
                nonlocal picture_joins, _fills_checked, _cached_fills
                if _fills_checked:
                    return _cached_fills
                _fills_checked = True
                from .edit_fx.env import aim_enabled
                from .media.ffmpeg import output_offsets_for_ranges

                if fx is None or not aim_enabled():
                    return []
                try:
                    from .media import cut_picture

                    fills, picture_joins = cut_picture.find(Path(video_path), effective_keep_ranges,
                                                            output_offsets or output_offsets_for_ranges(effective_keep_ranges))
                    _cached_fills = fills
                    return fills
                except Exception as exc:  # noqa: BLE001 - the clip renders as cut
                    logger.warning("cut_picture_failed error=%s", type(exc).__name__)
                    return []

            if direct_fleece_eligible and picture_fills():
                # Cut-picture fills overlay alternate frames on the source cut; keep Pass 1 for them.
                direct_fleece_eligible = False
                direct_single_range = False
                direct_multi_range = False

            if direct_single_range:
                rng_start, rng_end = effective_keep_ranges[0]
                if direct_fleece_eligible:
                    try:
                        src_dur = ffprobe_duration(video_path)
                        if src_dur > 0:
                            rng_end = min(rng_end, src_dur)
                    except Exception:
                        pass
                expected_duration = max(0.0, rng_end - rng_start)
            elif direct_multi_range:
                if output_offsets is not None and len(output_offsets) == len(effective_keep_ranges):
                    expected_duration = max(
                        0.0,
                        float(output_offsets[-1]) + effective_keep_ranges[-1][1] - effective_keep_ranges[-1][0],
                    )
                else:
                    expected_duration = rendered_ranges_duration(effective_keep_ranges)
            else:
                expected_duration = 0.0

            def ensure_source_clip() -> Path:
                nonlocal source_materialized, picture_joins
                if not source_materialized:
                    ephemeral_kwargs = (
                        {"ephemeral": True, **({"seekable": True} if fx is not None else {})}
                        if render_source_ranges_ffmpeg is _DEFAULT_RENDER_SOURCE_RANGES
                        else {}
                    )
                    fills = picture_fills() if ephemeral_kwargs else []

                    def cut(**shown: Any) -> bool:
                        return render_source_ranges_ffmpeg(
                            video_path,
                            effective_keep_ranges,
                            source_clip_path,
                            **ephemeral_kwargs,
                            **offsets_kwargs,
                            **shown,
                        )

                    done = bool(fills) and cut(fills=fills)
                    if not done:
                        if fills:
                            logger.warning("cut_picture_failed error=render")
                            picture_joins = None
                        if not cut():
                            raise RuntimeError("ffmpeg source-range render failed")
                    try:
                        # A shot change a few frames from either end would open or close the clip on another scene.
                        from .media.edge_shots import hold_stray_edge_shots
                        hold_stray_edge_shots(source_clip_path)
                    except Exception as exc:  # noqa: BLE001 - the clip renders as cut
                        logger.warning("Edge shot check failed (%s); keeping the cut as it is", exc)
                    source_materialized = True
                return source_clip_path

            # Overlap independent read-only pre-render analysis passes (edge-shot check,
            # vertical layout planning, and burned-in source caption OCR) in parallel when
            # rendering directly from the source. If the rare (<2%) stray-edge-shot check
            # triggers, we discard direct pre-analysis and fall back to Pass 1 cleanly.
            precomputed_vertical = None
            precomputed_plan_report: Dict[str, Any] = {}
            precomputed_source_captions: Any = _UNSET
            speaker_turns: List[Dict[str, Any]] = []
            speaker_words: List[Dict[str, Any]] = []

            if direct_single_range or direct_multi_range:
                direct_slice_preview: Dict[str, Any] = (
                    {"clip_start": effective_keep_ranges[0][0], "clip_duration": expected_duration}
                    if direct_single_range
                    else {"keep_ranges": effective_keep_ranges, **offsets_kwargs}
                )
                src_w_direct, src_h_direct = ffprobe_video_size(video_path)
                if reframe_format == "vertical" and get_config().speaker_framing:
                    try:
                        speaker_turns, speaker_words = build_clip_speaker_turns(
                            video_path, effective_keep_ranges, **offsets_kwargs
                        )
                    except Exception as exc:
                        logger.warning("Speaker turn extraction failed: %s", exc)

                def _check_edges() -> bool:
                    try:
                        from .media.edge_shots import has_stray_edge_shots_in_ranges

                        return bool(
                            has_stray_edge_shots_in_ranges(
                                video_path, effective_keep_ranges, expected_duration
                            )
                        )
                    except Exception as exc:  # noqa: BLE001 - keep direct path on check error
                        logger.warning("Direct edge-shot check failed (%s); continuing", exc)
                        return False

                def _plan_vertical_direct():
                    try:
                        from .edit_fx.env import aim_enabled

                        return build_vertical_filter_plan(
                            video_path, src_w_direct, src_h_direct, speaker_turns, speaker_words,
                            report=precomputed_plan_report,
                            **({"allow_kenburns": False} if fx is not None else {}),
                            **({"recording": Path(video_path)} if aim_enabled() else {}),
                            **direct_slice_preview,
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Vertical layout planning failed: %s", exc)
                        return None

                def _analyze_captions_direct():
                    try:
                        from .media.source_captions import analyze_source_captions

                        transcript_data = load_cached_transcript_data(video_path)
                        clip_words = (
                            get_words_for_keep_ranges(transcript_data, effective_keep_ranges, **offsets_kwargs)
                            if transcript_data
                            else []
                        )
                        analyze_kw: Dict[str, Any] = {}
                        if len(effective_keep_ranges) >= 2:
                            analyze_kw["keep_ranges"] = effective_keep_ranges
                            if output_offsets is not None:
                                analyze_kw["output_offsets"] = output_offsets
                        else:
                            analyze_kw["clip_start"] = effective_keep_ranges[0][0]
                            analyze_kw["clip_duration"] = expected_duration
                        return analyze_source_captions(video_path, clip_words, **analyze_kw)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Burned-in caption detection failed: %s", exc)
                        return _UNSET

                want_vertical_direct = reframe_format == "vertical"
                want_captions_direct = bool(add_subtitles)
                task_count = 1 + int(want_vertical_direct) + int(want_captions_direct)
                if task_count > 1:
                    with ContextPool(max_workers=task_count) as pre_pool:
                        edge_fut = pre_pool.submit(_check_edges)
                        vert_fut = pre_pool.submit(_plan_vertical_direct) if want_vertical_direct else None
                        cap_fut = pre_pool.submit(_analyze_captions_direct) if want_captions_direct else None
                        has_stray = edge_fut.result()
                        if not has_stray:
                            if vert_fut is not None:
                                precomputed_vertical = vert_fut.result()
                            if cap_fut is not None:
                                precomputed_source_captions = cap_fut.result()
                else:
                    has_stray = _check_edges()

                if has_stray:
                    # Rare clip with a stray shot change within 0.35s of an edge:
                    # fall back to Pass 1 so hold_stray_edge_shots freezes it cleanly.
                    direct_single_range = False
                    direct_multi_range = False
                    precomputed_vertical = None
                    precomputed_plan_report = {}
                    precomputed_source_captions = _UNSET

            if not (direct_single_range or direct_multi_range):
                ensure_source_clip()
                if (fx is not None and reframe_format == "vertical" and (caption_override or {}).get("words") is None
                        and _nobody_speaks(video_path, effective_keep_ranges)):
                    # The film tells its story in writing: our captions say it, and the picture is cut without it.
                    from .media import written

                    told = written.take(source_clip_path)
                    if told:
                        caption_override, add_subtitles = {**(caption_override or {}), "words": told}, True

            active_input_path = video_path if (direct_single_range or direct_multi_range) else source_clip_path
            direct_slice_kwargs: Dict[str, Any] = {}
            if direct_single_range:
                direct_slice_kwargs = {
                    "clip_start": effective_keep_ranges[0][0],
                    "clip_duration": expected_duration,
                }
            elif direct_multi_range:
                direct_slice_kwargs = {
                    "keep_ranges": effective_keep_ranges,
                    **offsets_kwargs,
                }

            # Output dimensions are known ahead of the render: vertical modes are
            # always 1080x1920, "original" keeps the (even) source size. Knowing
            # them lets us build the ASS captions up front and burn them in the
            # SAME pass as reframing — one encode instead of two.
            src_w, src_h = ffprobe_video_size(active_input_path)
            _cached_clip_duration: Optional[float] = (
                expected_duration if (direct_single_range or direct_multi_range) else None
            )

            def _clip_duration() -> float:
                nonlocal _cached_clip_duration
                if _cached_clip_duration is None:
                    _cached_clip_duration = ffprobe_duration(source_clip_path)
                return _cached_clip_duration
            if reframe_format == "original":
                # Captions are burned after the 1080p/60 scale, so their play
                # resolution has to be the capped display size. A 4K or rotated
                # master would otherwise place them on the unscaled frame.
                geometry = probe_video_geometry(active_input_path)
                if geometry is not None:
                    target_width, target_height = fit_within_1080p(
                        geometry.display_width, geometry.display_height
                    )
                    target_width, target_height = round_to_even(target_width), round_to_even(target_height)
                else:
                    target_width, target_height = round_to_even(src_w), round_to_even(src_h)
            else:
                target_width, target_height = 1080, 1920

            vertical_plan = None
            caption_y = None
            plan_report: Dict[str, Any] = {}
            if reframe_format == "vertical":
                from .edit_fx.env import aim_enabled

                if precomputed_vertical is not None:
                    video_filter, mode, caption_y = precomputed_vertical
                    vertical_plan = (video_filter, mode)
                    plan_report = precomputed_plan_report
                else:
                    if not speaker_turns and not speaker_words and get_config().speaker_framing:
                        try:
                            speaker_turns, speaker_words = build_clip_speaker_turns(
                                video_path, effective_keep_ranges, **offsets_kwargs
                            )
                        except Exception as exc:
                            logger.warning("Speaker turn extraction failed: %s", exc)
                    try:
                        video_filter, mode, caption_y = build_vertical_filter_plan(
                            active_input_path, src_w, src_h, speaker_turns, speaker_words,
                            report=plan_report,
                            # FX path: never Ken Burns; fx-core draws an editable push instead (one zoom source).
                            **({"allow_kenburns": False} if fx else {}),
                            **({"recording": Path(video_path)} if aim_enabled() else {}),
                            **direct_slice_kwargs,
                        )
                        vertical_plan = (video_filter, mode)
                    except Exception as exc:
                        logger.warning("Vertical layout planning failed: %s", exc)
                        caption_y = None
                if vertical_plan is not None and add_subtitles and aim_enabled() and not plan_report.get("letterbox"):
                    # Captions of the source's own at the very bottom go with the rows they stand on, and the picture is laid out without them.
                    try:
                        from .media.source_captions import caption_strip

                        if precomputed_source_captions is _UNSET:
                            precomputed_source_captions = _find_source_captions(
                                video_path, active_input_path, effective_keep_ranges, output_offsets, direct_slice_kwargs)
                        strip = caption_strip(precomputed_source_captions)
                        if strip and plan_report.get("kind") != "gaming":
                            without: Dict[str, Any] = {}
                            again = build_vertical_filter_plan(
                                active_input_path, src_w, src_h, speaker_turns, speaker_words, report=without, captions_below=strip, recording=Path(video_path),
                                **({"allow_kenburns": False} if fx else {}), **direct_slice_kwargs)
                            if without.get("letterbox"):
                                (video_filter, mode, caption_y), plan_report = again, without
                                vertical_plan = (video_filter, mode)
                    except Exception as exc:  # noqa: BLE001 - they are painted out then
                        logger.warning("caption_strip_failed error=%s", type(exc).__name__)
            if layout_report is not None and reframe_format == "vertical_fit":
                from .media.reframing import build_full_frame_filter
                vertical_plan = (build_full_frame_filter(), "complex")
                plan_report["kind"] = "fit"
                plan_report["foregrounds"] = [framing_report.foreground(
                    0, _clip_duration(), "fit", "explicit_fit",
                    1080 * src_h / max(1, src_w), [0, 0, src_w, src_h])]
            if layout_report is not None and caption_y is not None:
                layout_report["caption_y"] = caption_y
            if layout_report is not None and vertical_plan is not None:
                # The editor replays this exact plan instead of guessing a
                # centre crop (see bake_editor_layout).
                try:
                    layout_report["vertical_layout"] = {
                        "kind": plan_report.get("kind") or "generated",
                        "video_filter": vertical_plan[0],
                        "mode": vertical_plan[1],
                        "width": src_w,
                        "height": src_h,
                        "duration": _clip_duration(),
                        # Interview shots: the studio derives its caption rows from them.
                        **({"segments": plan_report["interview_segments"]}
                           if plan_report.get("interview_segments") else {}),
                    }
                    layout = layout_report["vertical_layout"]
                    layout["framing"] = framing_report.for_plan(plan_report, layout["duration"], reframe_format)
                except Exception as exc:
                    logger.warning("Could not record the vertical layout for the editor: %s", exc)

            # The source's own burned-in text: read it, then leave our captions off (the source already captions
            # the speech and the layout shows it whole), paint the cut-off lines out of cropped shots, or keep
            # ours clear of its band (media.source_captions).
            source_caption_band = None
            caption_action = "none"
            inline_mask_out: Dict[str, Any] = {}
            if add_subtitles:
                try:
                    source_caption_band, caption_action = _resolve_source_captions(
                        video_path, active_input_path, effective_keep_ranges, output_offsets, reframe_format,
                        (src_w, src_h), plan_report, vertical_plan,
                        keep_ours=(caption_override or {}).get("words") is not None,
                        clip_start=effective_keep_ranges[0][0] if direct_single_range else 0.0,
                        clip_duration=expected_duration if (direct_single_range or direct_multi_range) else None,
                        ensure_source_clip=ensure_source_clip if (direct_single_range or direct_multi_range) else None,
                        inline_mask_out=(
                            inline_mask_out
                            if ((fx is None or direct_fleece_eligible) and (direct_single_range or direct_multi_range) and vertical_plan is not None)
                            else None
                        ),
                        precomputed_found=precomputed_source_captions,
                    )
                except Exception as exc:
                    logger.warning("Burned-in caption detection failed: %s", exc)
                    source_caption_band, caption_action = None, "none"
                if caption_action == "suppress":
                    add_subtitles = False
                if inline_mask_out.get("graph") and vertical_plan is not None:
                    from .media.source_captions import apply_source_mask_filter

                    vertical_plan = apply_source_mask_filter(
                        vertical_plan[0], vertical_plan[1], inline_mask_out["graph"]
                    )
                if source_materialized and (direct_single_range or direct_multi_range):
                    # Masking painted out burned-in captions on source_clip_path; render from it.
                    active_input_path = source_clip_path
                    direct_single_range = False
                    direct_multi_range = False
            if plan_report.get("painted_caption_y") is not None:
                caption_y = plan_report["painted_caption_y"]
                if layout_report is not None:
                    layout_report["caption_y"] = caption_y
            if layout_report is not None and caption_action != "none":
                layout_report["source_captions"] = caption_action
            if layout_report is not None and source_caption_band is not None:
                layout_report["source_caption_band"] = source_caption_band
                if isinstance(layout_report.get("vertical_layout"), dict) and plan_report.get("interview_segments"):
                    layout_report["vertical_layout"]["caption_band"] = list(source_caption_band)

            override = caption_override or {}
            ass_font_size = override.get("font_size") or font_size
            position_y = override["position_y"] if override.get("position_y") is not None else caption_y
            override_kwargs: Dict[str, Any] = {}
            if override.get("words") is not None:
                override_kwargs["caption_words"] = list(override["words"])
            if override.get("highlight_words"):
                override_kwargs["highlight_words"] = list(override["highlight_words"])

            # A title at the top of a frame-filling crop can land on the speaker's eyes: look at the heads in the
            # composed picture while it shows (once per clip), so the title goes beneath one it would cover.
            hook_heads_cache: List[Any] = []
            opening_picture, composed_plan, hook_seams = vertical_plan, {}, ()
            if hook_title and fx is None:
                try:
                    opening_picture, composed_plan, hook_seams = _opening_picture(
                        reframe_format, active_input_path, (src_w, src_h), vertical_plan, speaker_turns, speaker_words)
                except Exception as exc:  # noqa: BLE001 - the render then makes its own plan, as without a title
                    logger.warning("Could not plan the picture under the hook title: %s", exc)

            def hook_heads() -> Optional[List[Any]]:
                if not hook_heads_cache:
                    hook_heads_cache.append(_hook_title_heads(
                        active_input_path, opening_picture, effective_keep_ranges, output_offsets,
                        # A clip materialised for painting is read whole; the source is read by its ranges.
                        direct_slice_kwargs if (direct_single_range or direct_multi_range) else {},
                        size=(target_width, target_height),
                    ))
                return hook_heads_cache[0]

            def build_ass(
                include_captions: bool,
                hook: Optional[str],
                template_override: Optional[Dict[str, Any]] = None,
                time_map=None,
                censor_spans=None,
            ) -> Optional[Path]:
                if not (include_captions or hook or point_labels):
                    return None
                built = build_assemblyai_ass_subtitles(
                    video_path,
                    start_time,
                    end_time,
                    target_width,
                    target_height,
                    ass_path,
                    font_family,
                    ass_font_size,
                    font_color,
                    caption_template,
                    effective_keep_ranges,
                    hook_title=hook,
                    include_captions=include_captions,
                    position_y_override=position_y,
                    avoid_band=source_caption_band,
                    # A hook-only ASS over fx-core captions must not overwrite where fx-core drew them.
                    caption_layout_report=layout_report if (include_captions or fx is None) else None,
                    **offsets_kwargs,
                    **labels_kwargs,
                    **override_kwargs,
                    **({"template_override": template_override} if template_override else {}),
                    **({"time_map": time_map} if time_map is not None else {}),
                    **({"censor_spans": censor_spans} if censor_spans else {}),
                    # A game writes its characters' lines on the screen; captions would say them twice. The same
                    # under a reactor: the source panel shows the game's or the video's own subtitles.
                    # When the source's lines were painted out, every line gets a caption.
                    **({"drop_screen_words": True}
                       if include_captions and plan_report.get("kind") in ("gaming", "reaction")
                       and caption_action != "mask" else {}),
                    # Only stacked interview openings move the hook title.
                    **_interview_hook_kwargs(plan_report),
                    # Passed only when heads were seen: without them nothing about the title changes.
                    **({"hook_heads": hook_heads(), **({"hook_seams": hook_seams} if hook_seams else {})}
                       if hook and hook_heads() else {}),
                    # Lines spoken in a stacked two-shot sit on its seam, clear of both faces.
                    **(_pair_caption_rows_kwargs(plan_report, target_height)
                       if include_captions and override.get("position_y") is None and source_caption_band is None
                       else {}),
                    # A Dynamic edits clip rendered without the drawing stage: heavy outlined type, no boxes.
                    **({"hook_heavy": True} if fx is not None else {}),
                )
                return ass_path if built else None

            if fx is not None:
                direct_fleece_active = direct_fleece_eligible and (direct_single_range or direct_multi_range)
                framed_ok = _render_fx_ladder(
                    fx,
                    source_clip_path=source_clip_path,
                    final_clip_path=final_clip_path,
                    reframe_format=reframe_format,
                    width=target_width,
                    height=target_height,
                    src_size=(src_w, src_h),
                    effective_keep_ranges=effective_keep_ranges,
                    output_offsets=output_offsets,
                    add_subtitles=add_subtitles,
                    hook_title=hook_title,
                    font_family=font_family,
                    font_size=ass_font_size,
                    font_color=font_color,
                    caption_template=caption_template,
                    caption_y=position_y,
                    caption_y_pinned=override.get("position_y") is not None,
                    source_caption_band=source_caption_band,
                    caption_words=override.get("words"),
                    highlight_words=override.get("highlight_words"),
                    speaker_turns=speaker_turns,
                    speaker_words=speaker_words,
                    vertical_plan=vertical_plan,
                    plan_report=plan_report,
                    broll_overlays=broll_overlays,
                    layout_report=layout_report,
                    build_ass=build_ass,
                    max_short_side=max_short_side,
                    point_labels=bool(point_labels),
                    recording_path=Path(video_path),
                    picture_joins=picture_joins,
                    logo=logo,
                    direct_source_path=Path(video_path) if direct_fleece_active else None,
                    direct_single_range=direct_single_range if direct_fleece_active else False,
                    direct_multi_range=direct_multi_range if direct_fleece_active else False,
                    direct_duration=expected_duration if direct_fleece_active else None,
                    ensure_source_clip=ensure_source_clip if direct_fleece_active else None,
                    inline_mask_graph=inline_mask_out.get("graph") if direct_fleece_active else None,
                )
                if not framed_ok:
                    raise RuntimeError("ffmpeg reframe render failed")
                shutil.move(str(final_clip_path), str(output_path))
                clip_checks.check_clip(output_path, layout_report, ass_path=ass_path, fonts_dir=ass_fonts_dir(font_family),
                                       painted_rows=plan_report.get("painted_rows"))
                framing_report.log_render(layout_report)
                logger.info(f"Successfully created clip with ffmpeg: {output_path}")
                return True

            burn_ass_path: Optional[Path] = None
            fonts_dir: Optional[Path] = None
            # An FX template without fx (its planning failed) burns its legacy ASS fallback, as the ladder's
            # none level does. Legacy templates take the unchanged call.
            from .edit_fx.contracts import is_fx_template

            ass_template = (
                get_template(get_template(caption_template).get("ass_fallback") or "default")
                if is_fx_template(caption_template)
                else None
            )
            if (add_subtitles or hook_title or point_labels) and build_ass(
                add_subtitles, hook_title, template_override=ass_template
            ):
                burn_ass_path = ass_path
                fonts_dir = ass_fonts_dir(
                    font_family or (ass_template or get_template(caption_template))["font_family"]
                )

            direct_render_kwargs: Dict[str, Any] = {}
            if direct_single_range:
                direct_render_kwargs = {
                    "input_start": effective_keep_ranges[0][0],
                    "input_duration": expected_duration,
                    "input_audio_stream": select_audio_stream_index(video_path),
                }
            elif direct_multi_range:
                direct_render_kwargs = {
                    "input_ranges": effective_keep_ranges,
                    "input_output_offsets": output_offsets,
                    "input_audio_stream": select_audio_stream_index(video_path),
                }

            # Pick an early frame (~0.8s into the clip when hook titles are visible)
            # that is guaranteed to exist even on very short clips.
            thumb_duration = expected_duration or duration
            thumb_frame_index = min(24, max(0, int(min(thumb_duration, 3.0) * 0.30 * OUTPUT_FPS)))

            def render(overlays, *, use_direct: bool = True):
                in_path = active_input_path if use_direct else ensure_source_clip()
                extra_kw = direct_render_kwargs if use_direct else {}
                with fused_webp_thumbnail(
                    final_clip_path,
                    temp_thumb_path,
                    frame_index=thumb_frame_index,
                ):
                    return render_reframed_clip_ffmpeg(
                        in_path,
                        final_clip_path,
                        reframe_format,
                        subtitle_ass_path=burn_ass_path,
                        fonts_dir=fonts_dir,
                        speaker_turns=speaker_turns,
                        speaker_words=speaker_words,
                        **{"vertical_plan": vertical_plan, **composed_plan},
                        broll_overlays=overlays,
                        **({"max_short_side": max_short_side} if max_short_side else {}),
                        **({"normalize_copied_audio": True} if normalize_copied_audio else {}),
                        **({"logo": logo} if logo is not None else {}),
                        **extra_kw,
                    )[0]

            framed_ok = render(broll_overlays, use_direct=True)
            broll_applied = bool(broll_overlays) and framed_ok
            if not framed_ok and direct_render_kwargs:
                # Safety net: if a direct single-pass or fused multi-range render fails,
                # materialize Pass 1 and retry on the legacy two-pass path.
                logger.warning("Direct/fused render failed; retrying via two-pass intermediate clip")
                framed_ok = render(broll_overlays, use_direct=False)
                broll_applied = bool(broll_overlays) and framed_ok
            if not framed_ok and broll_overlays:
                # Stock footage must never cost the user the clip itself.
                logger.warning("Render with B-roll failed; rendering the clip without it")
                framed_ok = render(None, use_direct=not source_materialized)
                if not framed_ok and direct_render_kwargs and not source_materialized:
                    framed_ok = render(None, use_direct=False)
            if layout_report is not None:
                layout_report["broll_applied"] = broll_applied
            if not framed_ok:
                raise RuntimeError("ffmpeg reframe render failed")

            shutil.move(str(final_clip_path), str(output_path))
            if temp_thumb_path.is_file() and temp_thumb_path.stat().st_size > 0:
                try:
                    shutil.move(str(temp_thumb_path), str(clip_thumbnail_path(output_path)))
                except OSError as exc:
                    logger.debug("Could not move fused thumbnail alongside %s: %s", output_path, exc)
            clip_checks.check_clip(output_path, layout_report, ass_path=burn_ass_path, fonts_dir=fonts_dir,
                                   painted_rows=plan_report.get("painted_rows"))
            framing_report.log_render(layout_report)
            logger.info(f"Successfully created clip with ffmpeg: {output_path}")
            return True

    except Exception as e:
        logger.error(f"Failed to create clip: {e}")
        return False


# --------------------------------------------------------------------------- dynamic edits (FINAL §6.1, §6.6)

# Passage breaks: a junction whose source gap is at least this long reads as a new passage (AP-M2).
FX_PASSAGE_GAP_SECONDS = 3.0
# A/V check after a warped render: video and audio must agree within one frame (G4).
FX_AV_TOLERANCE_SECONDS = 0.034
# The hook title band starts a little after 0 (its fade in), FINAL §6.1.2.
FX_HOOK_WINDOW_START = 0.12
# Shortest span cue kept after the plan is clamped to the probed stage-1 length.
FX_MIN_SPAN_SECONDS = 0.04


def fx_junctions(
    keep_ranges: List[Tuple[float, float]],
    output_offsets: Optional[List[float]] = None,
    group_output_starts: Optional[List[Optional[float]]] = None,
) -> Tuple[List[float], List[float]]:
    """Junction centres on the clip (E) timeline, and the subset that starts a new passage.

    ``cuts`` are ``offset_i + fade_i / 2`` for every junction (AR-m2; hard cuts have fade 0). A junction is a
    passage break when its source gap is at least ``FX_PASSAGE_GAP_SECONDS`` or it jumps backwards (a cold-open
    teaser), or when it starts a workflow group (``group_output_starts``).
    """
    from .media.ffmpeg import junction_fades_for_offsets, output_offsets_for_ranges

    ranges = normalize_source_ranges(keep_ranges)
    if len(ranges) < 2:
        return [], []
    offsets = list(output_offsets) if output_offsets is not None else output_offsets_for_ranges(ranges)
    if len(offsets) != len(ranges):
        return [], []
    fades = junction_fades_for_offsets(ranges, offsets)
    group_starts = [float(v) for v in group_output_starts or [] if v is not None and float(v) > 0]
    cuts: List[float] = []
    breaks: List[float] = []
    for index in range(1, len(ranges)):
        centre = round(float(offsets[index]) + fades[index - 1] / 2.0, 3)
        cuts.append(centre)
        gap = ranges[index][0] - ranges[index - 1][1]
        starts_group = any(abs(start - float(offsets[index])) < 1e-3 for start in group_starts)
        if gap >= FX_PASSAGE_GAP_SECONDS or gap < -1e-6 or starts_group:
            breaks.append(centre)
    return cuts, breaks


def fx_broll_windows(overlays: Optional[List[Dict[str, Any]]]) -> List[Tuple[float, float]]:
    """Clip-timeline windows covered by stock cutaways (placements or overlays: ``start`` + ``duration``)."""
    windows: List[Tuple[float, float]] = []
    for overlay in overlays or []:
        try:
            start = max(0.0, float(overlay["start"]))
            end = start + float(overlay["duration"])
        except (KeyError, TypeError, ValueError):
            continue
        if end > start:
            windows.append((round(start, 3), round(end, 3)))
    return sorted(windows)


def clamp_fx_plan(plan: "FxPlan", duration: float) -> "FxPlan":
    """The plan cut to the probed stage-1 length (AR-M13): spans clipped, cues past the end dropped."""
    if not duration or duration <= 0 or duration >= float(plan.edit_duration) - 1e-6:
        return plan
    from .edit_fx.contracts import INSTANT_KINDS

    cues = []
    for cue in plan.cues:
        if cue.kind in INSTANT_KINDS:
            if cue.start < duration - 1e-6:
                cues.append(cue)
            continue
        if cue.start >= duration - FX_MIN_SPAN_SECONDS:
            continue
        cues.append(cue if cue.end <= duration else cue.model_copy(update={"end": round(duration, 3)}))
    return plan.model_copy(update={"cues": tuple(cues), "edit_duration": float(duration)})


def fx_caption_words(
    words: List[Dict[str, Any]], highlight_words: Optional[List[str]] = None
) -> List[Dict[str, Any]]:
    """Caption words for fx-core: ``{id, start, end, text, highlight}``.

    Emphasis follows the legacy captions (power words, numbers) unless the caption edit names the highlighted
    words itself.
    """
    out = [dict(word) for word in words or [] if isinstance(word, dict)]
    if highlight_words:
        wanted = {normalize_token(str(text)) for text in highlight_words if str(text).strip()}
        for word in out:
            word["highlight"] = normalize_token(str(word.get("text", ""))) in wanted
        return out
    if any("highlight" in word for word in out):
        return out
    try:
        _, emphasis = annotate_caption_words(out, enable_emoji=False)
    except Exception as exc:  # noqa: BLE001 - emphasis is decorative
        logger.debug("Caption emphasis unavailable for FX captions: %s", exc)
        emphasis = set()
    for index, word in enumerate(out):
        word["highlight"] = index in emphasis
    return out


def _hex_luma(value: Optional[str]) -> Optional[float]:
    text = str(value or "").strip().lstrip("#")
    if len(text) < 6:
        return None
    try:
        r, g, b = (int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return None
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def fx_font_color(template: Dict[str, Any], font_color: Optional[str]) -> Optional[str]:
    """The task colour for FX captions. Templates with dark text on a light card keep their dark text when the
    task colour is the create default (white): white on a white card would be unreadable."""
    if not font_color:
        return None
    template_luma = _hex_luma(template.get("font_color"))
    if (
        template_luma is not None
        and template_luma < 0.35
        and template.get("background")
        and str(font_color).strip().upper() in ("#FFFFFF", "#FFF", "WHITE")
    ):
        return None
    return font_color


def fx_caption_y(
    template: Dict[str, Any],
    *,
    font_size: Optional[int],
    width: int,
    height: int,
    position_y: Optional[float],
    avoid_band: Optional[Tuple[float, float]],
) -> float:
    """The caption centre the legacy ASS would use (safe-area clamp, moved clear of burned-in captions)."""
    from .media.captions import caption_center_clear_of_band

    base_size = int(font_size) if font_size else int(template.get("font_size") or 32)
    font_px = get_scaled_font_size(base_size, width)
    text_height = int(font_px * 1.5)
    pos = float(position_y) if position_y is not None else float(template.get("position_y", 0.80))
    y_pos = get_safe_vertical_position(height, text_height, pos)
    if avoid_band is not None:
        y_pos = caption_center_clear_of_band(y_pos, text_height, avoid_band, height)
    return max(0.0, min(1.0, y_pos / height))


def _av_mismatch(path: Path) -> bool:
    """True when the video and audio streams of ``path`` differ by more than a frame."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=60,
        )
        streams = json.loads(result.stdout or "{}").get("streams") or []
    except Exception as exc:  # noqa: BLE001 - an unreadable probe is not a mismatch; the chain checked frames
        logger.warning("fx_av_check_unavailable (%s)", exc)
        return False
    durations: Dict[str, float] = {}
    for stream in streams:
        try:
            durations.setdefault(stream.get("codec_type"), float(stream.get("duration")))
        except (TypeError, ValueError):
            continue
    if "video" not in durations or "audio" not in durations:
        return False
    return abs(durations["video"] - durations["audio"]) > FX_AV_TOLERANCE_SECONDS


# Vertical layouts made of separate panels (reactor over source, call tiles, two speakers at once, a camera over
# gameplay): no frame zooms. They report no ``panel_windows``: the panels are there for the whole clip.
FX_PANEL_LAYOUTS = frozenset({"reaction", "stack", "overlap", "gaming"})


def _nobody_speaks(video_path: Path, keep_ranges: List[Tuple[float, float]]) -> bool:
    """A clip without a word in it: lines in the picture ("After 1 week") are what tells its story, nobody's subtitles."""
    from .edit_fx.env import aim_enabled

    if not aim_enabled():
        return False
    transcript = load_cached_transcript_data(video_path)
    return transcript is not None and not get_words_for_keep_ranges(transcript, keep_ranges)


def _find_source_captions(video_path: Path, clip_path: Path, keep_ranges: List[Tuple[float, float]],
                          output_offsets: Optional[List[float]], analyze_kwargs: Dict[str, Any]) -> Any:
    from .media.source_captions import analyze_source_captions

    transcript_data = load_cached_transcript_data(video_path)
    offsets_kwargs = {"output_offsets": output_offsets} if output_offsets is not None else {}
    clip_words = get_words_for_keep_ranges(transcript_data, keep_ranges, **offsets_kwargs) if transcript_data else []
    return analyze_source_captions(clip_path, clip_words, **analyze_kwargs)


def _resolve_source_captions(
    video_path: Path,
    source_clip_path: Path,
    keep_ranges: List[Tuple[float, float]],
    output_offsets: Optional[List[float]],
    reframe_format: str,
    source_size: Tuple[int, int],
    plan_report: Dict[str, Any],
    vertical_plan: Optional[Tuple[str, str]],
    keep_ours: bool = False,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    ensure_source_clip=None,
    inline_mask_out: Optional[Dict[str, Any]] = None,
    precomputed_found: Any = _UNSET,
) -> Tuple[Optional[Tuple[float, float]], str]:
    """Deal with text the source burns in: (band our captions must avoid, action taken).

    The action is ``media.source_captions.plan_caption_action``'s: "suppress" (the caller leaves the spoken
    captions off), "mask" (the cut-off lines were painted out of ``source_clip_path`` here; nothing to avoid),
    "avoid" (the returned band, in output coordinates) or "none". ``keep_ours`` (captions the user edited)
    never suppresses.
    """
    from .edit_fx import env as fx_env
    from .media.reframing import caption_probe_plan
    from .media.source_captions import (
        band_in_output,
        build_mask_caption_filter,
        cropped_intervals,
        cut_intervals,
        detect_rendered_caption_band,
        mask_caption_band,
        painted_caption_row,
        plan_caption_action,
        spoken_lines,
        without_cut_rows,
    )

    direct_mode = ensure_source_clip is not None
    analyze_kwargs: Dict[str, Any] = {}
    if direct_mode:
        if len(keep_ranges) >= 2:
            analyze_kwargs["keep_ranges"] = keep_ranges
            if output_offsets is not None:
                analyze_kwargs["output_offsets"] = output_offsets
        elif clip_duration is not None:
            analyze_kwargs["clip_start"] = clip_start
            analyze_kwargs["clip_duration"] = clip_duration
    if precomputed_found is not _UNSET:
        found = precomputed_found
    else:
        found = _find_source_captions(video_path, source_clip_path, keep_ranges, output_offsets, analyze_kwargs)
    src_w, src_h = source_size
    if fx_env.aim_enabled() and plan_report.get("letterbox") and reframe_format == "vertical":
        top, bottom = plan_report["letterbox"]
        found = without_cut_rows(found, top / src_h, bottom / src_h)
    if plan_report.get("words_panel") and reframe_format == "vertical":
        found = None            # a question on a panel of its own, shown whole: nobody's subtitles
    if found is None:
        return None, "none"
    duration = float(clip_duration) if clip_duration is not None else ffprobe_duration(source_clip_path)
    kind = plan_report.get("kind") if reframe_format == "vertical" and vertical_plan is not None else None
    layout = {"kind": kind, "interview_segments": plan_report.get("interview_segments"),
              **({"foregrounds": plan_report.get("foregrounds")} if fx_env.aim_enabled() else {})}
    cropped = cropped_intervals(
        reframe_format, src_w, src_h, duration, layout if reframe_format == "vertical" else None)
    # A crop that holds the source's lines whole does not cut them (a portrait picture set in a 16:9 frame).
    # Only the scene plan reports its crops; composed layouts (stacked, game, reaction) cut.
    cut = cut_intervals(found, cropped, plan_report.get("crop_windows") if kind is not None else None)
    action = plan_caption_action(found, cropped, duration, cut=cut)
    if action == "suppress" and any(shot.get("kind") == "slide" for shot in plan_report.get("foregrounds") or []):
        # A verse that is read out stands in a panel of its own, small. It is no caption track, and no longer where it was.
        return None, "none"
    if action == "suppress" and keep_ours:
        action = "avoid"
    if fx_env.aim_enabled() and kind is not None and action in {"avoid", "mask"}:
        # Lines that say now and then what is being said: ours say it too, all the time, and an aimed shot cuts them wherever it looks.
        now_and_then = spoken_lines(found)
        if now_and_then is not None:
            found = now_and_then if action == "avoid" else found
            action, cropped = "mask", [(0.0, duration)]
    if action == "mask" and _nobody_speaks(video_path, keep_ranges):
        action = "none"
    if action == "mask":
        plan_report["painted_rows"] = [band.band for band in found.paintable]
        # A streamer's or a reactor's camera sits in this same frame: the paint goes around it, never over the face.
        cameras = [tuple(box) for box in plan_report.get("camera_boxes") or ()] if kind is not None else []
        if inline_mask_out is not None:
            mask_graph = build_mask_caption_filter(
                source_clip_path,
                found,
                cropped or [],
                **({"exclude_boxes": cameras} if cameras else {}),
                **analyze_kwargs,
            )
            if mask_graph is not None:
                inline_mask_out["graph"] = mask_graph
                logger.info("Source captions painted out inline during final render; one caption layer remains")
                plan_report["painted_caption_y"] = painted_caption_row(found, kind)
                return None, "mask"
            action = "avoid"
        else:
            mask_target = ensure_source_clip() if ensure_source_clip is not None else source_clip_path
            if mask_caption_band(mask_target, found, cropped or [],
                                 **({"exclude_boxes": cameras} if cameras else {})):
                logger.info("Source captions painted out of the cropped shots; one caption layer remains")
                plan_report["painted_caption_y"] = painted_caption_row(found, kind)
                return None, "mask"
            action = "avoid"
    if action == "suppress":
        logger.info("Source already captions the speech; leaving generated captions off")
        return None, "suppress"
    band = band_in_output(found, reframe_format, src_w, src_h, kind)
    if band is None and reframe_format != "original":
        # Split, stacked and game layouts move the band: look at the composed picture.
        try:
            probe_filter, probe_mode = caption_probe_plan(source_clip_path, reframe_format, vertical_plan)
            band = (
                detect_rendered_caption_band(source_clip_path, probe_filter, probe_mode, duration, **analyze_kwargs)
                if analyze_kwargs
                else detect_rendered_caption_band(source_clip_path, probe_filter, probe_mode, duration)
            )
        except Exception as exc:  # noqa: BLE001 - fall back to the rows the source wrote in
            logger.warning("Could not locate the source captions in the composed picture: %s", exc)
        if band is None and kind not in {"gaming", "reaction", "interview", "stack", "overlap"}:
            band = band_through_full_height_crop(found.band)
    return band, action


def _opening_picture(
    reframe_format: str,
    input_path: Path,
    src_size: Tuple[int, int],
    vertical_plan: Optional[Tuple[str, str]],
    speaker_turns: List[Dict[str, Any]],
    speaker_words: List[Dict[str, Any]],
) -> Tuple[Optional[Tuple[str, str]], Dict[str, Any], Tuple[float, ...]]:
    """The filter that composes the clip's picture, for a look under the hook title: ((filter, mode), the plan as
    render arguments so it is not made twice, the heights where stacked panels meet)."""
    if reframe_format == "original":
        return ("null", "vf"), {}, ()
    if reframe_format == "vertical_fit":
        from .media.reframing import build_full_frame_filter

        return (build_full_frame_filter(), "complex"), {}, ()
    if reframe_format in {"vertical_split", "vertical_pan"}:
        from .media.reframing import caption_probe_plan, detect_speaker_reframe_plan

        plan = detect_speaker_reframe_plan(input_path, reframe_format)
        if plan:
            return (caption_probe_plan(input_path, reframe_format, speaker_plan=plan), {"speaker_plan": plan},
                    (0.5,) if plan["mode"] == "split" else ())
        # Without two people to split or pan between, the render frames the clip as plain vertical.
        video_filter, mode, _ = build_vertical_filter_plan(
            input_path, src_size[0], src_size[1], speaker_turns, speaker_words)
        return (video_filter, mode), {"vertical_plan": (video_filter, mode)}, ()
    return vertical_plan, {}, ()


def _hook_title_heads(
    input_path: Path,
    picture: Optional[Tuple[str, str]],
    keep_ranges: List[Tuple[float, float]],
    output_offsets: Optional[List[float]],
    slice_kwargs: Dict[str, Any],
    size: Tuple[int, int] = (1080, 1920),
) -> Optional[List[Any]]:
    """The heads in the composed picture while the hook title shows (``media.caption_placement``), or None.

    ``picture`` is the filter that composes it. Every layout is looked at, also one with its own place for the title
    (a camera panel's edge) and one whose plan reported nobody: the plan samples the source sparsely and keeps only
    the people it frames. The clip's length comes from its ranges (as the caption builder takes it), so nothing is
    probed for it. Never raises: a failed look leaves the title where it was before.
    """
    if picture is None:
        return None
    from .media.caption_placement import PROBE_SIZE, heads_in_composed_picture
    from .media.common import hook_title_window

    try:
        if output_offsets is not None and len(output_offsets) == len(keep_ranges):
            duration = max(0.0, float(output_offsets[-1]) + keep_ranges[-1][1] - keep_ranges[-1][0])
        else:
            duration = rendered_ranges_duration(keep_ranges)
        scale = max(PROBE_SIZE) / max(size)
        return heads_in_composed_picture(
            input_path, picture[0], picture[1], hook_title_window(duration),
            size=(round_to_even(round(size[0] * scale)), round_to_even(round(size[1] * scale))), **slice_kwargs)
    except Exception as exc:  # noqa: BLE001 - placement is an improvement, never a reason to fail a render
        logger.warning("Could not look for heads under the hook title: %s", exc)
        return None


def _interview_hook_kwargs(plan_report: Dict[str, Any]) -> Dict[str, Any]:
    """Where a stacked interview opening puts the libass hook title: on the panel seam. (Dynamic edits draw their
    title with fx-core, which places it itself; this is the classic render and the fallback levels.)"""
    if plan_report.get("hook_center_y") is None:
        return {}
    return {"hook_center_y": plan_report["hook_center_y"]}


# Classic captions have one row for the clip, under the lowest face (about 81 % of the height). In a stacked
# two-shot that row is the mouth or the chin of the person in the lower half whenever they sit a little lower than
# planned. The seam between the halves is clear of both faces, which is where the intensity looks already put
# their captions. A two-shot shorter than this keeps the clip's row, so captions do not jump for a flash.
PAIR_CAPTION_MIN_SECONDS = 1.0
PAIR_CAPTION_ROW_Y = 0.5


def _pair_caption_rows_kwargs(plan_report: Dict[str, Any], height: int) -> Dict[str, Any]:
    """Caption rows for the stacked two-shots of an interview clip: (start, end, y in pixels), the seam."""
    if plan_report.get("kind") != "interview":
        return {}
    rows = [
        (float(shot["start"]), float(shot["end"]), int(round(height * PAIR_CAPTION_ROW_Y)))
        for shot in plan_report.get("interview_segments") or ()
        if shot.get("kind") == "pair" and float(shot["end"]) - float(shot["start"]) >= PAIR_CAPTION_MIN_SECONDS
    ]
    if not rows:
        return {}
    # A hook title on the seam has it while it shows.
    return {"caption_rows": rows, "caption_rows_after_hook": plan_report.get("hook_center_y") is not None}


# Intensity-look captions on an interview clip sit on the stacked seam on two-shots, at mid-chest on close-ups and
# below the picture on fitted shots (per-shot rows, edit_fx.caption_rows). A caption edit's own position pins the
# captions instead (no rows).
INTERVIEW_LOOK_CAPTION_Y = 0.5


def _without_warp(plan: "FxPlan") -> "FxPlan":
    return plan.model_copy(update={"cues": tuple(c for c in plan.cues if c.kind not in ("speed", "freeze"))})


def _burn_logo(path: Path, logo: LogoOverlay) -> bool:
    """Draw ``logo`` over a finished clip, in place. False leaves the clip as it was."""
    from .brand_logo import overlay_filters

    marked = path.with_name(f"{path.stem}.logo{path.suffix}")
    with tempfile.TemporaryDirectory(prefix=".logo-", dir=path.parent) as scratch:
        width, height = ffprobe_video_size(path)
        done = run_ffmpeg_command([
            "ffmpeg", "-y", "-i", str(path), "-vf", overlay_filters(None, logo, width, height, Path(scratch), source=path),
            "-map", "0:v:0", "-map", "0:a?", *build_final_video_encode_args(), "-c:a", "copy", "-movflags", "+faststart", str(marked),
        ])
    if done.returncode != 0:
        marked.unlink(missing_ok=True)
        return False
    os.replace(marked, path)
    return True


def _fleece_direct_candidate(
    fx: "FxRenderInput",
    *,
    reframe_format: str,
    point_labels: bool,
    video_path: Path,
    keep_ranges: List[Tuple[float, float]],
    caption_override: Optional[Dict[str, Any]],
    hook_title: Optional[str],
) -> bool:
    """True when this clip will render via Fleece and can skip full-res Pass 1 source materialization."""
    from .edit_fx import env as fx_env
    from .media import fleece

    plan = fx.plan
    if fx_env.fx_runtime() != "deno" or not (plan.style.active and plan.style.graphics):
        return False
    if reframe_format not in ("vertical", "vertical_fit") or point_labels or any(c.kind == "reaction" for c in plan.cues):
        return False
    words = (caption_override or {}).get("words")
    if words is None:
        words = fx.words
    effective_hook = "" if plan.hook_title_suppressed else (hook_title or "")
    if (not words and not effective_hook.strip()) or (words and plan.timing != "word" and fx.words):
        return False
    if not fleece.available(fx.fleece_plan):
        return False
    if (caption_override or {}).get("words") is None and _nobody_speaks(video_path, keep_ranges):
        return False
    return True


def _plan_footage_size(src_w: int, src_h: int) -> Tuple[int, int]:
    """Uncropped 480px max-side target matching Fleece ``uncropped()`` (no upscaling)."""
    longest = max(1, src_w, src_h)
    if longest <= 480:
        return max(2, round_to_even(src_w)), max(2, round_to_even(src_h))
    scale = 480.0 / float(longest)
    return max(128, round_to_even(round(src_w * scale))), max(128, round_to_even(round(src_h * scale)))


def _probe_direct_lufs(
    input_args: List[str],
    graph: str,
    *,
    duration: float,
    extra_inputs: Tuple[str, ...] = (),
) -> Optional[Tuple[float, Optional[float]]]:
    """Audio-only ``ebur128`` loudness (+ LRA spread) directly from source inputs without decoding video."""
    import math
    from .media import fx_audio

    if duration <= 0:
        return None
    audio_only_inputs = [tok for arg in input_args for tok in (("-vn", "-i") if arg == "-i" else (arg,))]
    command = [
        "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info",
        *audio_only_inputs, *extra_inputs,
        "-filter_complex", graph,
        "-map", "[fxa_meter]", "-f", "null", "-",
    ]
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=max(120.0, 2.0 * duration))
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("fx_direct_lufs_failed: %s", exc)
        return None
    matches = fx_audio._INTEGRATED.findall(proc.stderr) if proc.returncode == 0 else []
    if not matches:
        return None
    try:
        value = float(matches[-1])
    except ValueError:
        return None
    if not math.isfinite(value) or value <= fx_audio.SILENT_LUFS:
        return None
    spread = fx_audio._SPREAD.findall(proc.stderr)
    return value, float(spread[-1]) if spread else None


def _render_direct_fleece_base(
    *,
    source_path: Path,
    base_output: Path,
    plan_output: Optional[Path],
    keep_ranges: List[Tuple[float, float]],
    output_offsets: Optional[List[float]],
    direct_single_range: bool,
    src_size: Tuple[int, int],
    vertical_plan: Tuple[str, str],
    base_plan: "FxPlan",
    words: List[Dict[str, Any]],
    max_short_side: Optional[int],
    scratch_dir: Path,
) -> Tuple[bool, Optional[Any]]:
    """Render Fleece's ``base.mp4`` (and optional 480px video-only ``plan_footage.mp4``) in ONE decode of ``source_path``."""
    import math
    from contextlib import nullcontext
    from .edit_fx import env as fx_env
    from .edit_fx.warp import identity_warp
    from .media import fx_audio
    from .media.fx_chain import (
        AUDIO_BITRATE as FX_AUDIO_BITRATE,
        AUDIO_RATE as FX_AUDIO_RATE,
        FRAMING_THREADS,
        FxResult,
        QUIET_GAIN_LIMIT_DB,
        SHORT_FRAMES,
        STATIC_GAIN_LIMIT_DB,
        TARGET_LUFS,
        _library_fingerprint,
        probe_color,
        probe_output,
    )

    started = time.monotonic()
    timings: Dict[str, float] = {}
    out_w, out_h = 1080, 1920
    edit_duration = max(1.0 / OUTPUT_FPS, float(base_plan.edit_duration))
    out_frames = max(1, int(round(edit_duration * OUTPUT_FPS)))
    av_duration = out_frames / OUTPUT_FPS
    warp = identity_warp(edit_duration)
    bleeps_e = [(float(c.start), float(c.end)) for c in base_plan.cues if c.kind == "bleep" and c.end > c.start]

    cap_scale = short_side_scale_filter(out_w, out_h, max_short_side)
    if cap_scale is not None and max_short_side:
        ratio = max_short_side / float(min(out_w, out_h))
        expected_w, expected_h = round_to_even(round(out_w * ratio)), round_to_even(round(out_h * ratio))
    else:
        expected_w, expected_h = out_w, out_h

    work = Path(tempfile.mkdtemp(prefix="fleece-dirbase-", dir=str(scratch_dir)))
    try:
        audio_stream = select_audio_stream_index(source_path)
        fingerprint, bus_path = "", None
        if base_plan.has_audio:
            bus_started = time.monotonic()
            candidate = work / "fxbus.wav"
            try:
                if fx_audio.build_bus(base_plan, words_e=list(words or []), warp=warp,
                                      out_duration=av_duration, path=candidate):
                    bus_path, fingerprint = candidate, _library_fingerprint()
            except Exception as exc:  # noqa: BLE001 - bus is decorative; voice still renders
                logger.warning("fx_bus_failed (%s); rendering without SFX/music", exc)
            timings["bus"] = round((time.monotonic() - bus_started) * 1000.0, 1)

        if direct_single_range:
            rng_start = max(0.0, float(keep_ranges[0][0]))
            input_ctx = nullcontext((
                ["-ss", f"{rng_start:.3f}", "-t", f"{edit_duration:.3f}", "-i", str(source_path)],
                [(0, rng_start)],
                audio_stream,
            ))
        else:
            input_ctx = _range_inputs(source_path, keep_ranges, audio_stream, work)

        with input_ctx as (media_inputs, sources, resolved_audio):
            if resolved_audio is None:
                voice_src: Optional[str] = None
            elif direct_single_range:
                voice_src = f"[0:a:{resolved_audio}]{audio_edge_fades(edit_duration)}[{fx_audio.VOICE_LABEL}]"
            else:
                audio_parts, a_label = build_ranges_audio_preamble(
                    keep_ranges, sources, resolved_audio, output_offsets=output_offsets, label_prefix="fdira",
                )
                voice_src = f"{';'.join(audio_parts)};{a_label}anull[{fx_audio.VOICE_LABEL}]"

            loudness = fx_env.fx_loudnorm_mode()
            audio_graph_str: Optional[str] = None
            if voice_src is not None or bus_path is not None:
                voice_frag = voice_src or fx_audio.silent_voice_fragment(edit_duration)
                static_gain: Optional[float] = None
                mix_gain: Optional[float] = None
                if loudness == "static":
                    static_gain = 0.0
                    if voice_src is not None:
                        lufs_started = time.monotonic()
                        measured = fx_audio.measurement_fragment(voice_frag, bleeps_e)
                        meter_tail = f"[{fx_audio.VOICE_LABEL}]atrim=0:{fx_audio._num(edit_duration)},ebur128=framelog=verbose[fxa_meter]"
                        found = _probe_direct_lufs(media_inputs, f"{measured.strip().rstrip(';')};{meter_tail}", duration=edit_duration)
                        lufs, spread = found if found else (None, None)
                        if fx_env.aim_enabled() and lufs is not None:
                            steady = fx_audio.levelled(voice_frag, lufs, spread)
                            if steady != voice_frag:
                                voice_frag = steady
                                measured = fx_audio.measurement_fragment(voice_frag, bleeps_e)
                                refound = _probe_direct_lufs(media_inputs, f"{measured.strip().rstrip(';')};{meter_tail}", duration=edit_duration)
                                lufs = refound[0] if refound else None
                                logger.info("fx_voice_levelled spread=%.1f", spread)
                        if lufs is not None and math.isfinite(lufs):
                            limit = QUIET_GAIN_LIMIT_DB if fx_env.aim_enabled() else STATIC_GAIN_LIMIT_DB
                            static_gain = max(-limit, min(limit, TARGET_LUFS - lufs))
                        if bus_path is not None:
                            bus_idx = media_inputs.count("-i")
                            mix_graph = (
                                f"{measured.strip().rstrip(';')};"
                                f"[{fx_audio.VOICE_LABEL}]aresample={fx_audio.SAMPLE_RATE},aformat=sample_fmts=fltp:channel_layouts=stereo,"
                                f"atrim=0:{fx_audio._num(edit_duration)},volume={fx_audio._num(static_gain)}dB[fxa_mv];"
                                f"[{bus_idx}:a]aformat=sample_fmts=fltp:channel_layouts=stereo[fxa_mb];"
                                "[fxa_mv][fxa_mb]amix=inputs=2:duration=first:normalize=0:dropout_transition=0,"
                                "ebur128=framelog=verbose[fxa_meter]"
                            )
                            mix_found = _probe_direct_lufs(
                                media_inputs, mix_graph, duration=edit_duration, extra_inputs=("-i", str(bus_path)),
                            )
                            mix_gain = fx_audio.mix_gain_db(mix_found[0] if mix_found else None)
                        timings["lufs"] = round((time.monotonic() - lufs_started) * 1000.0, 1)
                audio_graph_str = fx_audio.audio_graph(
                    voice_fragment=voice_frag,
                    bleeps_e=bleeps_e,
                    warp=warp,
                    out_duration=av_duration,
                    has_bus=bus_path is not None,
                    voice_gain=1.0,
                    loudness=loudness,
                    static_gain_db=static_gain,
                    **({"mix_gain_db": mix_gain} if mix_gain is not None else {}),
                    loop_crossfade=0.0,
                )

            raw_filter, plan_mode = vertical_plan
            opt_filter = optimize_filtergraph_string(raw_filter, keep_sharpen=True)
            tail_cap = cap_scale
            if (
                cap_scale is not None
                and plan_mode == "vf"
                and ("scale=1080:1920:flags=lanczos" in opt_filter or "scale=1080:1920:flags=bicubic" in opt_filter)
                and "zoompan" not in opt_filter
                and "eval=frame" not in opt_filter
            ):
                opt_filter = (
                    opt_filter
                    .replace("scale=1080:1920:flags=lanczos", f"scale={expected_w}:{expected_h}:flags=lanczos", 1)
                    .replace("scale=1080:1920:flags=bicubic", f"scale={expected_w}:{expected_h}:flags=bicubic", 1)
                )
                tail_cap = None

            geometry = probe_video_geometry(source_path)
            is_hdr = bool(geometry and getattr(geometry, "hdr", False))
            hdr_tonemap = (
                "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
                "tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
                if is_hdr else None
            )
            color = probe_color(source_path)
            color_conv = (
                "" if (color == ("bt709", "tv") or is_hdr)
                else f"scale=flags=bicubic+accurate_rnd+full_chroma_int:in_color_matrix={color[0]}:in_range={color[1]}:out_color_matrix=bt709:out_range=tv,"
            )
            base_post = ",".join(
                step for step in (
                    f"fps={OUTPUT_FPS}",
                    f"setpts=N/({OUTPUT_FPS}*TB)",
                    hdr_tonemap,
                    tail_cap,
                    "setsar=1",
                    f"{color_conv}format=yuv420p",
                    "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
                )
                if step
            )

            def _wire_layout(src_label: str, flt: str, mode: str) -> Optional[Tuple[List[str], str]]:
                if mode == "vf":
                    return [f"{src_label}{flt}[fxp_v]"], "[fxp_v]"
                matches = list(re.finditer(r"\[0:v(?::0)?\]", flt))
                if len(matches) > 1:
                    dups = [f"[fdir_d{i}]" for i in range(len(matches))]
                    it = iter(dups)
                    rewritten = re.sub(r"\[0:v(?::0)?\]", lambda _m: next(it), flt)
                    prefix = [f"{src_label}split={len(matches)}{''.join(dups)}"]
                else:
                    rewritten = re.sub(r"\[0:v(?::0)?\]", src_label, flt)
                    prefix = []
                if rewritten.endswith("[v]"):
                    out_lbl = "[v]"
                elif rewritten.endswith("[vout]"):
                    out_lbl = "[vout]"
                else:
                    return None
                return [*prefix, rewritten], out_lbl

            plan_w, plan_h = _plan_footage_size(src_size[0], src_size[1])
            plan_scale = (
                f"scale={plan_w}:{plan_h}:flags=bicubic,setsar=1"
                if (plan_w, plan_h) != (round_to_even(src_size[0]), round_to_even(src_size[1]))
                else "setsar=1"
            )
            plan_post = ",".join(
                part for part in (hdr_tonemap, f"fps={OUTPUT_FPS}", f"setpts=N/({OUTPUT_FPS}*TB)", "format=yuv420p") if part
            )

            graph_parts: List[str] = []
            layout_filter = opt_filter
            if direct_single_range:
                src_v_label = "[fdir_vb_in]"
                if plan_output is not None:
                    graph_parts.append("[0:v:0]setpts=PTS-STARTPTS,split=2[fdir_vb_in][fdir_vp_in]")
                else:
                    graph_parts.append("[0:v:0]setpts=PTS-STARTPTS[fdir_vb_in]")
            else:
                pre_crop: Optional[str] = None
                if plan_output is None:
                    if plan_mode == "vf" and opt_filter:
                        m = re.match(r"^(crop=\d+:(?:\d+|ih):(?:x=')?\d+'?:(?:y=)?\d+),(.*)$", opt_filter)
                        if m:
                            pre_crop, layout_filter = m.group(1), m.group(2)
                    elif plan_mode == "complex" and opt_filter.startswith("[0:v]crop="):
                        m = re.match(r"^\[0:v\](crop=\d+:(?:\d+|ih):(?:x=')?\d+'?:(?:y=)?\d+),(.*)$", opt_filter)
                        if m and "[0:v]" not in m.group(2):
                            pre_crop, layout_filter = m.group(1), f"[0:v]{m.group(2)}"
                st_parts, st_v, _ = build_ranges_stitch_preamble(
                    keep_ranges, sources, None,
                    output_offsets=output_offsets,
                    pre_video_filter=pre_crop,
                    share_pre_filter=True,
                    fps=OUTPUT_FPS,
                )
                graph_parts.extend(st_parts)
                if plan_output is not None:
                    graph_parts.append(f"{st_v}split=2[fdir_vb_in][fdir_vp_in]")
                    src_v_label = "[fdir_vb_in]"
                else:
                    src_v_label = st_v

            wired = _wire_layout(src_v_label, layout_filter, plan_mode)
            if wired is None:
                return False, None
            layout_parts, layout_out = wired
            graph_parts.extend(layout_parts)
            graph_parts.append(f"{layout_out}{base_post}[fxv_out]")
            if plan_output is not None:
                graph_parts.append(f"[fdir_vp_in]{plan_scale},{plan_post}[fdir_plan]")

            all_inputs = list(media_inputs)
            if bus_path is not None:
                bus_idx = all_inputs.count("-i")
                all_inputs += ["-i", str(bus_path)]
                if audio_graph_str and bus_idx != fx_audio.BUS_INPUT_INDEX:
                    audio_graph_str = audio_graph_str.replace(f"[{fx_audio.BUS_INPUT_INDEX}:a]", f"[{bus_idx}:a]")
            if audio_graph_str:
                graph_parts.append(audio_graph_str)

            filter_threads = str(min(FRAMING_THREADS, max(2, resolve_ffmpeg_filter_threads())))
            cmd: List[str] = [
                "ffmpeg", "-y", "-nostdin", "-v", "error",
                "-filter_complex_threads", filter_threads, "-threads", str(FRAMING_THREADS),
                *all_inputs,
                "-filter_complex", ";".join(graph_parts),
                "-map", "[fxv_out]",
                *(["-map", "[fxa_out]"] if audio_graph_str else []),
                *build_layer_base_encode_args(),
                "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
                *(["-c:a", "aac", "-b:a", FX_AUDIO_BITRATE, "-ar", FX_AUDIO_RATE] if audio_graph_str else ["-an"]),
                "-frames:v", str(out_frames), "-movflags", "+faststart", str(base_output),
            ]
            if plan_output is not None:
                cmd += [
                    "-map", "[fdir_plan]", "-an", *NO_CHAPTERS,
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
                    "-g", str(OUTPUT_FPS), "-threads", "2", "-frames:v", str(out_frames), str(plan_output),
                ]

            enc_started = time.monotonic()
            done = run_ffmpeg_command(
                cmd, timeout=max(300, int(fx_env.fx_render_timeout(edit_duration))), optimize_filtergraph=False,
            )
            timings["p3"] = round((time.monotonic() - enc_started) * 1000.0, 1)
            if done.returncode != 0 or not base_output.is_file() or (plan_output is not None and not plan_output.is_file()):
                base_output.unlink(missing_ok=True)
                if plan_output is not None:
                    plan_output.unlink(missing_ok=True)
                return False, None

            probe = probe_output(base_output)
            if (
                probe is None
                or not (out_frames - SHORT_FRAMES <= probe["frames"] <= out_frames)
                or (probe["width"], probe["height"]) != (expected_w, expected_h)
            ):
                logger.warning("fleece_direct_base_probe_mismatch probe=%s expected=%sx%s frames=%s",
                               probe, expected_w, expected_h, out_frames)
                base_output.unlink(missing_ok=True)
                if plan_output is not None:
                    plan_output.unlink(missing_ok=True)
                return False, None

            timings["total"] = round((time.monotonic() - started) * 1000.0, 1)
            return True, FxResult(
                ok=True, width=expected_w, height=expected_h, level="safe",
                out_duration=out_frames / OUTPUT_FPS, face_track=None, applied_warp=[],
                timings=timings, library_fingerprint=fingerprint,
            )
    except Exception as exc:  # noqa: BLE001 - caller falls back to Pass 1 + chain cleanly
        logger.warning("fleece_direct_base_failed error=%s", exc)
        base_output.unlink(missing_ok=True)
        if plan_output is not None:
            plan_output.unlink(missing_ok=True)
        return False, None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _fleece_base_plan(plan: "FxPlan") -> "FxPlan":
    """The plan under a Fleece layer: the picture's own effects, sound and music. Fleece draws the words and graphics,
    so accents and stickers go, and so do the sounds that only belonged to them. It also cuts between wider and closer
    sizes of the picture, so the automatic zooms go with their hits; one the user placed stays. Time stays as it is
    (no warp): the layer is timed to the words of the clip."""
    gone = {c.beat for c in plan.cues if c.kind in ("accent", "sticker", "freeze") and c.beat}
    kept = {c.beat for c in plan.cues if c.beat and c.kind not in ("accent", "sticker", "freeze", "speed", "sfx")}
    cues = tuple(
        c for c in _without_warp(plan).cues
        if c.kind not in ("accent", "sticker") and not (c.kind == "sfx" and c.beat in gone - kept)
        and not (c.origin == "auto" and (c.kind == "zoom" or re.fullmatch(r"e\d+\.sfx", c.id)))
    )
    # A listed animated template only means captions here, and those are Fleece's.
    return plan.model_copy(update={"cues": cues, "template": "default"})


def _shows_a_game(plan_report: Dict[str, Any]) -> bool:
    """Not every camera beside a screen is a stream: calls and lessons have that layout too."""
    return (plan_report.get("gaming") or {}).get("game") is not False


# Times its own pixels: a small camera that fills the whole frame is a blur beyond that.
MOST_BLOWN_UP = 9.0


def _fleece_panels(plan_report: Dict[str, Any], duration: float) -> List[Dict[str, Any]]:
    """Where the picture is several pictures in one frame, for Fleece: it leaves those whole, except that a streamer's
    camera fills the frame when they react. Panels are fractions of the frame."""
    if plan_report.get("kind") == "gaming":
        panels = []
        for shot in plan_report.get("foregrounds") or []:
            panel: Dict[str, Any] = {"start": float(shot["start"]), "end": min(duration, float(shot["end"]))}
            if shot.get("facecam_panel"):
                x, y, w, h = shot["facecam_panel"]
                panel["face"] = {"x": x / 1080, "y": y / 1920, "w": w / 1080, "h": h / 1920}
                camera = shot.get("facecam")
                blown_up = camera and max(1080 / max(1, camera[2]), 1920 / max(1, camera[3])) > MOST_BLOWN_UP
                if blown_up or not _shows_a_game(plan_report):
                    panel["still"] = True
            panels.append(panel)
        return [panel for panel in panels if panel["end"] > panel["start"]] or [{"start": 0.0, "end": duration}]
    if plan_report.get("kind") in FX_PANEL_LAYOUTS:
        return [{"start": 0.0, "end": duration}]
    return [{"start": float(start), "end": float(end)} for start, end in plan_report.get("panel_windows") or () if end > start]


def _fleece_fitted(plan_report: Dict[str, Any], duration: float) -> List[Dict[str, Any]]:
    """Where the footage is a smaller picture in the middle of a blurred copy of itself: text belongs beside it."""
    found = []
    for shot in plan_report.get("foregrounds") or []:
        height = float(shot.get("foreground_height") or 1920) / 1920
        start, end = float(shot["start"]), min(duration, float(shot["end"]))
        if shot.get("kind") == "fit" and 0.05 <= height < 0.9 and end > start:
            found.append({"start": start, "end": end, "picture": {"x": 0.0, "y": round((1 - height) / 2, 4), "w": 1.0, "h": round(height, 4)}})
        elif shot.get("kind") == "slide" and end > start:
            # A drawing and its text, set to fill the frame above the captions: left as it is.
            _, top, _, tall = shot.get("card") or (0, 0.06 * 1920, 0, 0.6 * 1920)
            found.append({"start": start, "end": end, "picture": {"x": 0.0, "y": round(top / 1920, 4), "w": 1.0, "h": round(tall / 1920, 4)}})
    return found


def _fleece_wanted(fx: "FxRenderInput", plan: "FxPlan", *, reframe_format: str, point_labels: bool,
                   words: List[Dict[str, Any]], hook_title: str = "") -> bool:
    """Whether this clip gets the Fleece layer. What it cannot show yet keeps the ladder below it: a recap's point
    labels, GIF reactions, clips without exact word times, and formats that are not vertical. A clip in which nobody
    speaks gets it for its title."""
    if not (plan.style.active and plan.style.graphics):
        return False
    # Where nobody speaks, the words are lines that were written into the film, and their times are known (media/written.py).
    if not words and not hook_title.strip() or words and plan.timing != "word" and fx.words:
        return False
    if reframe_format == "original" or point_labels or any(c.kind == "reaction" for c in plan.cues):
        return False
    from .media import fleece

    return fleece.available(fx.fleece_plan)


def _is_hushed(recording: Optional[Path], ranges: List[Tuple[float, float]]) -> bool:
    """Whispers and brushes: no drum hit under the headline."""
    from .media import silent

    try:
        return recording is not None and silent.hushed(Path(recording), ranges)
    except Exception as exc:  # noqa: BLE001 - then it sounds like any other clip
        logger.warning("hushed_check_failed error=%s", type(exc).__name__)
        return False


def _fleece_recording(path: Optional[Path], used: List[Tuple[float, float]], starts: Optional[List[float]] = None):
    """The video a clip was cut from, for pictures of what it talks about. A partial YouTube download has its own time."""
    if path is None or not path.is_file():
        return None
    from .media import fleece
    from .media.ffmpeg import output_offsets_for_ranges
    from .youtube_source import load_time_map

    time_map = load_time_map(path)
    if time_map is None:
        return fleece.Recording(path, list(used), starts=tuple(starts or output_offsets_for_ranges(used)))
    return fleece.Recording(
        path, list(used), to_original=time_map.to_original,
        to_local=lambda seconds: time_map.to_local(seconds) if time_map.contains(seconds) else None,
        starts=tuple(starts or output_offsets_for_ranges(used)),
    )


def _capture_fx_event(event: str, properties: Dict[str, Any]) -> None:
    """PostHog ``fx_render`` / ``fx_render_failed`` (no content). Never raises."""
    try:
        from .observability import get_posthog_client, get_trace_id, get_user_id

        client = get_posthog_client()
        if client is None:
            return
        props = dict(properties)
        trace_id = get_trace_id()
        if trace_id and trace_id != "-":
            props["trace_id"] = trace_id
        user_id = get_user_id()
        if not user_id:
            props["$process_person_profile"] = False
        client.capture(event, distinct_id=str(user_id or "supoclip-worker"), properties=props)
    except Exception as exc:  # noqa: BLE001 - analytics never breaks a render
        logger.debug("Could not capture %s: %s", event, exc)


def _fx_stage(error: Optional[str]) -> str:
    return (error or "unknown").split(":", 1)[0].strip()[:20] or "unknown"


@dataclass
class _FxChainFailure:
    """Stands in for an ``FxResult`` when the chain could not even start (ladder bookkeeping only)."""
    error: str
    ok: bool = False
    applied_warp: List[Dict[str, Any]] = field(default_factory=list)
    timings: Dict[str, float] = field(default_factory=dict)
    face_track: Optional[Dict[str, Any]] = None
    library_fingerprint: str = ""


def _fx_ladder_setup(
    fx: "FxRenderInput",
    *,
    source_clip_path: Path,
    effective_keep_ranges: List[Tuple[float, float]],
    output_offsets: Optional[List[float]],
    broll_overlays: Optional[List[Dict[str, Any]]],
    kenburns_eligible: bool,
    fx_template: bool,
    template: Dict[str, Any],
    layout_kind: Optional[str] = None,
    panel_windows: "tuple[tuple[float, float], ...] | list" = (),
    interview_segments: "list[dict] | tuple" = (),
    src_size: Optional[Tuple[int, int]] = None,
    caption_y_pinned: bool = False,
    caption_template: str,
    add_subtitles: bool,
    hook_title: Optional[str],
    font_family: Optional[str],
    font_size: Optional[int],
    font_color: Optional[str],
    width: int,
    height: int,
    caption_y: Optional[float],
    source_caption_band: Optional[Tuple[float, float]],
    caption_words: Optional[List[Dict[str, Any]]],
    highlight_words: Optional[List[str]],
    report: Dict[str, Any],
    clip_duration: Optional[float] = None,
):
    """The render inputs shared by the full and safe levels: the plan clamped to the probed stage-1 length (with
    baseline pushes where Ken Burns would have been), bleep spans, the fx-core caption style, the caption words and
    the hook band."""
    from .edit_fx.baseline import baseline_pushes
    from .edit_fx.caption_style import fx_caption_style
    from .edit_fx.contracts import caption_look_for
    from .media.common import HOOK_TITLE_MIN_SECONDS, hook_title_window

    probed_duration = float(clip_duration) if clip_duration is not None else ffprobe_duration(source_clip_path)
    plan = clamp_fx_plan(fx.plan, probed_duration)
    duration = float(plan.edit_duration)
    cuts, _ = fx_junctions(effective_keep_ranges, output_offsets)
    all_broll_windows = fx_broll_windows(broll_overlays)
    if layout_kind in FX_PANEL_LAYOUTS:
        # A zoom of the whole frame would cross the seam between stacked panels: keep the planned reframes out.
        plan = plan.model_copy(update={"cues": tuple(
            c for c in plan.cues if not (c.kind == "zoom" and c.origin == "auto"))})
    elif panel_windows:
        # An interview stacks only its two-shots: reframes stay on the single-person shots, and a word behind the
        # speaker would be cut by the panel edge there.
        def on_panels(c) -> bool:
            return any(c.start < end and start < max(c.end, c.start + 1e-3) for start, end in panel_windows)

        plan = plan.model_copy(update={"cues": tuple(
            c for c in plan.cues
            if not (on_panels(c) and ((c.kind == "zoom" and c.origin == "auto")
                                      or (c.kind == "accent" and c.variant == "behind")))
        )})
    # Slow baseline pushes only where the references use them: style-only and subtle (spec §3.5).
    if kenburns_eligible and plan.style.intensity in ("off", "subtle") and (plan.style.zooms or not plan.style.active):
        plan = baseline_pushes(plan, cuts=cuts, broll_windows=all_broll_windows)

    bleeps = (
        [(float(c.start), float(c.end)) for c in plan.cues if c.kind == "bleep" and c.end > c.start]
        if plan.timing == "word"
        else []
    )
    caption_style = None
    look = caption_look_for(caption_template, plan.style.intensity, plan.sensitivity)
    if fx_template and add_subtitles and look != "template":
        # Intensity looks own font, size and position; a layout's caption row (a stacked layout's seam) wins over
        # the look's default, and burned-in source captions still push it clear.
        from .edit_fx.caption_style import LOOKS, look_caption_style, look_size_px
        from .media.captions import caption_center_clear_of_band

        y = float(caption_y) if caption_y is not None else float(LOOKS[look]["y"])
        rows: tuple = ()
        if (layout_kind == "interview" or (layout_kind == "compositor" and interview_segments)) and not caption_y_pinned:
            # A row per shot, where the references put captions: on the seam of a stacked two-shot, at mid-chest on
            # a close-up, below the picture of a fitted graphic; never on the lower person's face. The row changes
            # at the first caption group after a cut (fx-core). A caption edit's own position pins them instead.
            from .edit_fx.caption_rows import interview_caption_rows

            y = INTERVIEW_LOOK_CAPTION_Y
            rows = interview_caption_rows(
                interview_segments, text_px=look_size_px(look, width), width=width, height=height,
                source_size=src_size, band=source_caption_band, duration=duration,
            )
        if source_caption_band is not None:
            text_height = int(look_size_px(look, width) * 1.5)
            y = caption_center_clear_of_band(y * height, text_height, source_caption_band, height) / height
        caption_style = look_caption_style(
            caption_template, look, width=width, height=height, caption_y=max(0.0, min(1.0, y)),
            font_color=fx_font_color(template, font_color), rows=rows,
        )
        if rows:
            report["caption_rows"] = [row.model_dump(mode="json") for row in rows]
        report["caption_y"] = caption_style.y
    elif fx_template and add_subtitles:
        caption_style = fx_caption_style(
            template,
            template_id=caption_template,
            font_family=font_family,
            font_size=font_size,
            font_color=fx_font_color(template, font_color),
            width=width,
            height=height,
            caption_y=fx_caption_y(
                template, font_size=font_size, width=width, height=height,
                position_y=caption_y, avoid_band=source_caption_band,
            ),
            enabled=True,
        )
        # Where fx-core draws the captions: the studio and caption edits read it back from the sidecar.
        report["caption_y"] = caption_style.y
    words = fx_caption_words(list(caption_words) if caption_words is not None else list(fx.words), highlight_words)
    hook_window = None
    if hook_title:
        # == build_hook_title_ass: a very short clip shows the title throughout.
        hook_window = ((0.0, max(0.5, duration)) if duration <= HOOK_TITLE_MIN_SECONDS
                       else (FX_HOOK_WINDOW_START, hook_title_window(duration)))
    return plan, duration, bleeps, caption_style, words, hook_window


def _fx_hook_title(hook_title: str, *, plan: "FxPlan", caption_template: str, template: Dict[str, Any],
                   caption_style, font_family: Optional[str], window,
                   avoid: "Sequence[Tuple[float, float]]" = ()):
    """The hook title fx-core draws for a generated clip (``edit_fx.hook_title``)."""
    from .edit_fx.contracts import is_listed_fx_template
    from .edit_fx.hook_title import build_hook, hook_accent, hook_look

    look = hook_look(caption_template, plan.style.intensity, plan.sensitivity)
    return build_hook(
        hook_title, template_id=caption_template, look=look,
        # The listed styles' captions use the look's own font, whatever the task's font.
        font=None if is_listed_fx_template(caption_template) else (font_family or template.get("font_family")),
        accent=hook_accent(caption_template, look, caption_style, template),
        window=window, uppercase=bool(template.get("uppercase")), avoid=avoid,
    )


def _fx_hook_avoid(plan_report: Dict[str, Any], report: Dict[str, Any], window, font_px: Optional[float],
                   source_band: Optional[Tuple[float, float]], ass_captions: bool, height: int,
                   row_pinned: bool) -> List[Tuple[float, float]]:
    """The rows of text fx-core does not draw while its hook title shows: the captions the ASS layer burns (their
    row, and the seam of a stacked two-shot) and lines burned into the source."""
    bands = [source_band] if source_band is not None else []
    if ass_captions and report.get("caption_y") is not None:
        rows = [float(report["caption_y"])]
        if source_band is None and not row_pinned and window:
            rows += [y / height for start, end, y in _pair_caption_rows_kwargs(plan_report, height).get("caption_rows", ())
                     if start < window[1] and end > window[0]]
        half = max(0.03, float(font_px or 0) * 0.75 / height)
        bands += [(y - half, y + half) for y in dict.fromkeys(rows)]
    return [(max(0.0, top), min(1.0, bottom)) for top, bottom in bands]


def _render_fx_ladder(
    fx: "FxRenderInput",
    *,
    source_clip_path: Path,
    final_clip_path: Path,
    reframe_format: str,
    width: int,
    height: int,
    src_size: Tuple[int, int],
    effective_keep_ranges: List[Tuple[float, float]],
    output_offsets: Optional[List[float]],
    add_subtitles: bool,
    hook_title: Optional[str],
    font_family: Optional[str],
    font_size: Optional[int],
    font_color: Optional[str],
    caption_template: str,
    caption_y: Optional[float],
    source_caption_band: Optional[Tuple[float, float]],
    caption_words: Optional[List[Dict[str, Any]]],
    highlight_words: Optional[List[str]],
    speaker_turns: List[Dict[str, Any]],
    caption_y_pinned: bool = False,
    speaker_words: List[Dict[str, Any]],
    vertical_plan: Optional[Tuple[str, str]],
    plan_report: Dict[str, Any],
    broll_overlays: Optional[List[Dict[str, Any]]],
    layout_report: Optional[Dict[str, Any]],
    build_ass,
    max_short_side: Optional[int] = None,
    point_labels: bool = False,
    recording_path: Optional[Path] = None,
    picture_joins: Optional[List[float]] = None,
    logo: Optional[LogoOverlay] = None,
    direct_source_path: Optional[Path] = None,
    direct_single_range: bool = False,
    direct_multi_range: bool = False,
    direct_duration: Optional[float] = None,
    ensure_source_clip=None,
    inline_mask_graph: Optional[str] = None,
) -> bool:
    """Render one FX clip down the fallback ladder (FINAL §6.6). Returns whether ``final_clip_path`` was written.

    0. fleece (``edit_style.graphics``): the framed picture with its zooms, music and bleeps, and Fleece's captions,
       headline and animated graphics on top (``media/fleece.py``); anything that goes wrong continues with 1;
    1. full (fx chain with fx-core; skipped when ``FX_RUNTIME=off``), then full without B-roll after a P1
       failure with cutaways, and full with an identity warp when a warped render's A/V disagree;
    2. safe: P1 → P3 with the ASS fallback captions, the original hook title and the audio FX;
    3. none: the legacy render, with Ken Burns restored and the original hook title.

    ``FX_RUNTIME=legacy`` skips 1 and 2: every clip takes the legacy render. Every level draws ``logo``.
    """
    from .edit_fx import env as fx_env
    from .edit_fx.contracts import is_fx_template
    from .edit_fx.warp import build_warp
    from .media.fx_chain import FxRequest

    started = time.monotonic()
    report: Dict[str, Any] = layout_report if layout_report is not None else {}
    template = get_template(caption_template)
    fx_template = is_fx_template(caption_template)
    fallback_template = get_template(template.get("ass_fallback") or "default") if fx_template else None
    ass_fonts = ass_fonts_dir(font_family or get_template(caption_template)["font_family"])
    fallback_fonts = (
        ass_fonts_dir(font_family or fallback_template["font_family"]) if fallback_template else ass_fonts
    )

    plan = fx.plan
    duration = float(plan.edit_duration)
    kenburns_eligible = bool(plan_report.get("kenburns_eligible"))
    report["kenburns_eligible"] = kenburns_eligible
    bleeps: List[Tuple[float, float]] = []
    caption_style = None
    words: List[Dict[str, Any]] = []
    hook_window = None
    setup_error: Optional[str] = None
    try:
        plan, duration, bleeps, caption_style, words, hook_window = _fx_ladder_setup(
            fx,
            source_clip_path=source_clip_path,
            effective_keep_ranges=effective_keep_ranges,
            output_offsets=output_offsets,
            broll_overlays=broll_overlays,
            kenburns_eligible=kenburns_eligible,
            fx_template=fx_template,
            template=template,
            layout_kind=plan_report.get("kind"),
            panel_windows=plan_report.get("panel_windows") or (),
            interview_segments=plan_report.get("interview_segments") or (),
            src_size=src_size,
            caption_y_pinned=caption_y_pinned,
            caption_template=caption_template,
            add_subtitles=add_subtitles,
            hook_title=hook_title,
            font_family=font_family,
            font_size=font_size,
            font_color=font_color,
            width=width,
            height=height,
            caption_y=caption_y,
            source_caption_band=source_caption_band,
            caption_words=caption_words,
            highlight_words=highlight_words,
            report=report,
            clip_duration=direct_duration,
        )
    except Exception as exc:  # noqa: BLE001 - decorative layers never cost the clip: straight to the legacy render
        setup_error = f"setup: {exc}"
        logger.warning("fx_render_failed level=full error=%s", setup_error[:500])
        _capture_fx_event("fx_render_failed", {
            "stage": "setup", "level": "full", "error": setup_error[:300],
            "template": caption_template, "intensity": plan.style.intensity,
        })

    drawn_hook = None   # the title fx-core draws at level full (None: the ASS layer burns it, or there is none)

    def request(current_plan, overlays) -> "FxRequest":
        return FxRequest(
            plan=current_plan,
            words=words,
            caption=caption_style,
            face_track=fx.face_track,
            reaction_files=dict(fx.reaction_files or {}),
            broll_windows=tuple(fx_broll_windows(overlays)),
            hook_window=hook_window,
            hook=drawn_hook,
            loudness=fx_env.fx_loudnorm_mode(),
        )

    def chain(mode: str, current_plan, overlays, ass: Optional[Path], fonts: Optional[Path], *, layer_base: Optional[Path] = None):
        options: Dict[str, Any] = {"mode": mode, **({"intermediate": True} if layer_base else {})}
        fx_request = request(current_plan, overlays)
        effective_vertical_plan = vertical_plan
        if layer_base is not None:
            fx_request = replace(fx_request, caption=None, hook=None, hook_window=None)
            if vertical_plan is not None and render_reframed_clip_ffmpeg is _DEFAULT_RENDER_REFRAMED_CLIP:
                effective_vertical_plan = (optimize_filtergraph_string(vertical_plan[0], keep_sharpen=True), vertical_plan[1])
        ok = render_reframed_clip_ffmpeg(
            source_clip_path,
            layer_base or final_clip_path,
            reframe_format,
            subtitle_ass_path=ass,
            fonts_dir=fonts if ass else None,
            speaker_turns=speaker_turns,
            speaker_words=speaker_words,
            vertical_plan=effective_vertical_plan,
            broll_overlays=overlays,
            fx_request=fx_request,
            fx_report=options,
            **({"max_short_side": max_short_side} if max_short_side else {}),
            # Fleece lays pictures and films over its base, so there the logo comes last (``_burn_logo``).
            **({"logo": logo} if logo is not None and layer_base is None else {}),
        )[0]
        return ok, options.get("result")

    def downgrade(stage_from: str, result) -> None:
        error = getattr(result, "error", None) or "render failed"
        logger.warning("fx_render_failed level=%s error=%s", stage_from, error[:500])
        _capture_fx_event("fx_render_failed", {
            "stage": _fx_stage(error), "level": stage_from, "error": error[:300],
            "template": caption_template, "intensity": plan.style.intensity,
        })

    level: Optional[str] = None
    result = None
    applied_warp: List[Dict[str, Any]] = []
    broll_applied = False
    overlays = broll_overlays or None

    runtime = fx_env.fx_runtime()
    fleece_meta: Dict[str, Any] = {}
    # 0. fleece
    if setup_error is None and runtime == "deno" and _fleece_wanted(
        fx, plan, reframe_format=reframe_format, point_labels=point_labels, words=words,
        hook_title="" if plan.hook_title_suppressed else hook_title or "",
    ):
        from .edit_fx.censor import censored_words
        from .media import fleece

        base_result = None
        base_plan = _fleece_base_plan(plan)
        effective_headline = (hook_title or "").strip() if not plan.hook_title_suppressed else ""
        stored_plan = fleece.readable_plan(fx.fleece_plan)
        if stored_plan is not None and effective_headline and stored_plan.get("headline") != effective_headline:
            stored_plan = None
        needs_plan_footage = stored_plan is None and bool(
            fleece.project_words(censored_words(list(words), list(bleeps)), duration)
        )
        can_direct_base = (
            direct_source_path is not None
            and (direct_single_range or direct_multi_range)
            and not base_plan.draws
            and not overlays
            and vertical_plan is not None
            and reframe_format in ("vertical", "vertical_fit")
        )
        fleece_footage = source_clip_path
        prebuilt_base_path: Optional[Path] = None

        def _run_direct(base_out: Path, plan_out: Optional[Path]) -> Tuple[bool, Optional[Any]]:
            return _render_direct_fleece_base(
                source_path=direct_source_path,
                base_output=base_out,
                plan_output=plan_out,
                keep_ranges=effective_keep_ranges,
                output_offsets=output_offsets,
                direct_single_range=direct_single_range,
                src_size=src_size,
                vertical_plan=vertical_plan,
                base_plan=base_plan,
                words=words,
                max_short_side=max_short_side,
                scratch_dir=final_clip_path.parent,
            )

        if can_direct_base and needs_plan_footage:
            candidate_base = final_clip_path.with_name("fleece_direct_base.mp4")
            candidate_plan = final_clip_path.with_name("fleece_plan_footage.mp4")
            ok_direct, direct_res = _run_direct(candidate_base, candidate_plan)
            if ok_direct:
                prebuilt_base_path, fleece_footage, base_result = candidate_base, candidate_plan, direct_res
            else:
                can_direct_base = False
                if ensure_source_clip is not None:
                    ensure_source_clip()
        elif can_direct_base and not needs_plan_footage:
            # Stored plan or silent clip: fleece.render_layer never opens footage, only checks its parent dir.
            stub_footage = final_clip_path.with_name("fleece_stub_footage.mp4")
            stub_footage.write_bytes(b"")
            fleece_footage = stub_footage
        elif ensure_source_clip is not None:
            ensure_source_clip()

        def base(path: Path) -> bool:
            nonlocal base_result
            if prebuilt_base_path is not None and prebuilt_base_path.is_file():
                os.replace(prebuilt_base_path, path)
                return True
            if can_direct_base and not needs_plan_footage:
                ok_dir, dir_res = _run_direct(path, None)
                if ok_dir:
                    base_result = dir_res
                    return True
                if ensure_source_clip is not None:
                    ensure_source_clip()
            ok, base_result = chain("full" if base_plan.draws else "safe", base_plan, overlays, None, None, layer_base=path)
            if not ok and base_plan.draws:
                # Without the drawing stage it loses its zooms and flashes, not the graphics.
                downgrade("fleece base", base_result)
                ok, base_result = chain("safe", base_plan, overlays, None, None, layer_base=path)
            if not ok:
                logger.warning("fleece_base_failed error=%s", str(getattr(base_result, "error", None) or "unknown")[-500:])
            return ok

        try:
            out_size = (width, height)
            if max_short_side and min(out_size) > max_short_side:
                scale = max_short_side / min(out_size)
                out_size = (round_to_even(width * scale), round_to_even(height * scale))
            layer = fleece.render_layer(
                fleece.FleeceJob(
                    duration=duration,
                    size=out_size,
                    words=words,
                    spoken=list(fx.spoken) if fx.spoken is not None else words,
                    headline=effective_headline,
                    look=fleece.look_for(
                        caption_template, template, intensity=plan.style.intensity,
                        serious=plan.sensitivity == "serious", sfx=plan.style.sfx and not _is_hushed(recording_path, effective_keep_ranges), captions=add_subtitles,
                        font_color=fx_font_color(template, font_color), pinned_y=caption_y if caption_y_pinned else None,
                        gaming=bool(plan_report.get("game")) or plan_report.get("kind") == "gaming" and _shows_a_game(plan_report),
                        funny=plan.mood == "funny",
                    ),
                    bleeps=bleeps,
                    text_band=source_caption_band,
                    highlight_chosen=bool(highlight_words),
                    stored=fx.fleece_plan,
                    zooms=plan.style.zooms and not any(c.kind == "zoom" and c.origin != "auto" for c in plan.cues),
                    jumps=picture_joins if picture_joins is not None else fx_junctions(effective_keep_ranges, output_offsets)[0],
                    panels=_fleece_panels(plan_report, duration),
                    fitted=_fleece_fitted(plan_report, duration),
                    still=any(shot.get("reason") == "cover" for shot in plan_report.get("foregrounds") or []),
                    covered=fx_broll_windows(overlays),
                    recording=_fleece_recording(recording_path, effective_keep_ranges, output_offsets),
                ),
                footage=fleece_footage,
                base=base,
                output=final_clip_path,
            )
            if logo is not None and not _burn_logo(final_clip_path, logo):
                raise fleece.FleeceError("logo", "the logo could not be drawn")
            if _av_mismatch(final_clip_path):
                raise fleece.FleeceError("check", "audio and video lengths differ")
        except Exception as exc:  # noqa: BLE001 - graphics never cost the clip: go on with the ladder as it was
            final_clip_path.unlink(missing_ok=True)
            error = str(exc) if isinstance(exc, fleece.FleeceError) else f"unexpected: {type(exc).__name__}: {exc}"
            logger.warning("fx_render_failed level=fleece error=%s", error[:500])
            _capture_fx_event("fx_render_failed", {
                "stage": getattr(exc, "stage", "unexpected"), "level": "fleece", "error": error[:300],
                "template": caption_template, "intensity": plan.style.intensity,
            })
        else:
            level, result, broll_applied = "fleece", base_result, bool(overlays)
            # What rendered: time was left alone. The accents stay in the plan for the studio and for other levels.
            plan = _without_warp(plan)
            report["fleece_plan"] = layer.plan
            fleece_meta = {
                "graphics": layer.scenes, "graphics_pictures": layer.pictures, "graphics_films": layer.films, "graphics_dropped": layer.dropped, "graphics_reused": layer.reused,
                "graphics_cost_usd": layer.cost_usd, "fleece_plan_ms": layer.timings.get("plan"),
                "fleece_base_ms": layer.timings.get("base"), "fleece_render_ms": layer.timings.get("render"),
            }
        finally:
            if prebuilt_base_path is not None:
                prebuilt_base_path.unlink(missing_ok=True)
            if fleece_footage != source_clip_path:
                fleece_footage.unlink(missing_ok=True)

    # Materialize source_clip_path lazily if Fleece was skipped or failed and we fall down the ladder.
    if level is None and ensure_source_clip is not None:
        try:
            ensure_source_clip()
        except Exception as exc:  # noqa: BLE001
            logger.error("Could not materialize fallback source clip: %s", exc)
            return False

    # 1. full
    if level is None and setup_error is None and runtime == "deno":
        try:
            warp = build_warp(plan.cues if fx_env.fx_warp_enabled() else (), duration)
            # A plan that only adds sound needs no drawing stage (P1 → P3 renders all of it), unless the clip has a
            # title: fx-core draws that, so every Dynamic edits clip gets the same title whatever else it has.
            mode = "full" if plan.draws or (hook_title and not plan.hook_title_suppressed) else "safe"
            # With the drawing stage, fx-core draws the title and the ASS layer carries none; without it libass burns the title.
            fx_hook = mode == "full" and bool(hook_title) and not plan.hook_title_suppressed
            ass_hook = None if (fx_hook or plan.hook_title_suppressed) else hook_title
            full_ass = build_ass(
                add_subtitles and not fx_template,
                ass_hook,
                time_map=warp.to_output if warp.nontrivial else None,
                censor_spans=bleeps,
            )
            if fx_hook:
                drawn_hook = _fx_hook_title(
                    hook_title, plan=plan, caption_template=caption_template, template=template,
                    caption_style=caption_style, font_family=font_family, window=hook_window,
                    avoid=_fx_hook_avoid(plan_report, report, hook_window, font_size, source_caption_band,
                                         add_subtitles and not fx_template, height, caption_y_pinned),
                )
            ok, result = chain(mode, plan, overlays, full_ass, ass_fonts)
            if not ok and overlays and _fx_stage(getattr(result, "error", None)) == "p1":
                downgrade("full", result)
                overlays = None
                ok, result = chain(mode, plan, None, full_ass, ass_fonts)
            if ok and result is not None and result.applied_warp and _av_mismatch(final_clip_path):
                logger.warning("fx_av_mismatch: retrying with an identity warp")
                _capture_fx_event("fx_render_failed", {
                    "stage": "av_check", "level": "full", "error": "audio and video lengths differ",
                    "template": caption_template, "intensity": plan.style.intensity,
                })
                identity_ass = build_ass(add_subtitles and not fx_template, ass_hook, censor_spans=bleeps)
                ok, result = chain(mode, _without_warp(plan), overlays, identity_ass, ass_fonts)
        except Exception as exc:  # noqa: BLE001 - an unexpected chain error drops a level, never the clip
            ok, result = False, _FxChainFailure(error=f"setup: {exc}")
        if ok:
            level = "full"
            applied_warp = list(result.applied_warp) if result is not None else []
            broll_applied = bool(overlays)
        elif _fx_stage(getattr(result, "error", None)) == "cancelled":
            return False
        else:
            downgrade("full", result)
    overlays = broll_overlays or None

    drawn_hook = None
    # 2. safe: no deno, no warp, no picture FX; the ASS fallback captions, the original hook title and the audio FX.
    if level is None and setup_error is None and runtime != "legacy":
        try:
            safe_ass = build_ass(add_subtitles, hook_title, template_override=fallback_template, censor_spans=bleeps)
            ok, result = chain("safe", plan, overlays, safe_ass, fallback_fonts)
            if not ok and overlays and _fx_stage(getattr(result, "error", None)) == "p1":
                downgrade("safe", result)
                overlays = None
                ok, result = chain("safe", plan, None, safe_ass, fallback_fonts)
        except Exception as exc:  # noqa: BLE001
            ok, result = False, _FxChainFailure(error=f"setup: {exc}")
        if ok:
            level = "safe"
            broll_applied = bool(overlays)
        else:
            downgrade("safe", result)
            result = None

    # 3. none: the legacy render exactly as today, Ken Burns included.
    if level is None:
        legacy_plan = vertical_plan
        if reframe_format == "vertical" and vertical_plan is not None:
            try:
                rebuilt_report: Dict[str, Any] = {}
                video_filter, legacy_mode, _ = build_vertical_filter_plan(
                    source_clip_path, src_size[0], src_size[1], speaker_turns, speaker_words,
                    report=rebuilt_report,
                )
                legacy_plan = (video_filter, legacy_mode)
                if inline_mask_graph:
                    from .media.source_captions import apply_source_mask_filter

                    legacy_plan = apply_source_mask_filter(legacy_plan[0], legacy_plan[1], inline_mask_graph)
                if "vertical_layout" in report:
                    report["vertical_layout"] = {
                        **report["vertical_layout"],
                        "kind": rebuilt_report.get("kind") or report["vertical_layout"].get("kind"),
                        "video_filter": video_filter,
                        "mode": legacy_mode,
                        "framing": framing_report.for_plan(rebuilt_report, report["vertical_layout"]["duration"], reframe_format),
                    }
            except Exception as exc:  # noqa: BLE001 - keep the FX-path plan (no Ken Burns) if replanning fails
                logger.warning("Could not rebuild the Ken Burns layout for the legacy render: %s", exc)
        legacy_ass = build_ass(add_subtitles, hook_title, template_override=fallback_template)

        def render(current_overlays):
            return render_reframed_clip_ffmpeg(
                source_clip_path,
                final_clip_path,
                reframe_format,
                subtitle_ass_path=legacy_ass,
                fonts_dir=fallback_fonts if legacy_ass else None,
                speaker_turns=speaker_turns,
                speaker_words=speaker_words,
                vertical_plan=legacy_plan,
                broll_overlays=current_overlays,
                **({"max_short_side": max_short_side} if max_short_side else {}),
                **({"logo": logo} if logo is not None else {}),
            )[0]

        ok = render(broll_overlays)
        broll_applied = bool(broll_overlays) and ok
        if not ok and broll_overlays:
            logger.warning("Render with B-roll failed; rendering the clip without it")
            ok = render(None)
        if not ok:
            return False
        level = "none"

    report["broll_applied"] = broll_applied
    report["fx_level"] = level
    report["applied_warp"] = applied_warp if level == "full" else []
    report["face_track"] = (result.face_track if (level in ("full", "fleece") and result is not None) else None) or fx.face_track
    if level != "fleece" and fx.fleece_plan:
        # This render fell back; the graphics are still there for the next one.
        report["fleece_plan"] = fx.fleece_plan
    report["fx_plan"] = plan
    timings = dict(getattr(result, "timings", None) or {})
    _capture_fx_event("fx_render", {
        "intensity": plan.style.intensity,
        "template": caption_template,
        "fx_level": level,
        "cues": len(plan.cues),
        "warp": bool(report["applied_warp"]),
        "duration_ms": round((time.monotonic() - started) * 1000.0, 1),
        "p1_ms": timings.get("p1"),
        "p2_ms": timings.get("p2"),
        "p3_ms": timings.get("p3"),
        "analysis_ms": timings.get("analysis"),
        "library_fingerprint": getattr(result, "library_fingerprint", "") or "",
        **fleece_meta,
    })
    logger.info("fx_render level=%s cues=%d warp=%s", level, len(plan.cues), bool(report["applied_warp"]))
    return True


def _segment_fx_input(segment: Dict[str, Any]) -> Optional["FxRenderInput"]:
    """The ready plan ``create_video_clips`` stored on a segment, or None (legacy render). Lenient read."""
    raw = segment.get("edit_fx")
    if not raw:
        return None
    from .edit_fx.compat import known_fields, log_dropped
    from .edit_fx.contracts import FxPlan

    try:
        if isinstance(raw, FxPlan):
            plan = raw
        else:
            clean, dropped = known_fields(FxPlan, dict(raw))
            log_dropped("batch.edit_fx", dropped)
            plan = FxPlan.model_validate(clean)
    except Exception as exc:  # noqa: BLE001 - an unreadable plan renders the clip without FX
        logger.warning("fx_segment_plan_unreadable (%s); rendering without effects", exc)
        return None
    files = {
        str(cue_id): Path(path)
        for cue_id, path in (segment.get("fx_reaction_files") or {}).items()
        if path
    }
    return FxRenderInput(
        plan=plan,
        words=list(segment.get("fx_words") or []),
        reaction_files=files,
        face_track=segment.get("face_track") or None,
        fleece_plan=segment.get("fleece_plan") or None,
    )


def save_fx_render(
    clip_path: Path,
    *,
    style: Dict[str, Any],
    beats: Optional[Dict[str, Any]],
    report: Dict[str, Any],
    template: str,
) -> Dict[str, Any]:
    """Write the FX sidecar keys of a rendered clip and return its ``generated_clips.fx_meta``.

    The stored plan is the plan as rendered (clamped, with baseline pushes) and ``edit_fx_warp`` the warp the mp4
    actually carries (AI-H4). ``vertical_layout`` is recorded too, so the studio replays the clip's framing.
    """
    from .clip_source_map import client_fx_level, save_clip_edit_fx

    plan = report.get("fx_plan")
    level = report.get("fx_level") or "none"
    plan_json = plan.model_dump(mode="json") if hasattr(plan, "model_dump") else dict(plan or {})
    save_clip_edit_fx(
        clip_path,
        style=dict(style or {}),
        beats=beats,
        plan=plan_json,
        face_track=report.get("face_track"),
        fx_level=level,
        applied_warp=list(report.get("applied_warp") or []),
        fleece_plan=report.get("fleece_plan"),
    )
    save_clip_vertical_layout(clip_path, report.get("vertical_layout"))
    return {
        "fx_level": client_fx_level(level),
        "timing": plan_json.get("timing") or "none",
        "intensity": (plan_json.get("style") or {}).get("intensity") or "off",
        "template": template,
        # Asked for: whether the clip really has them (the page says when it does not).
        **({"graphics": level == "fleece"} if (plan_json.get("style") or {}).get("graphics") else {}),
    }


def clip_output_path(output_dir: Path, index: int, segment: Dict[str, Any]) -> Path:
    start = segment["start_time"].replace(":", "")
    end = segment["end_time"].replace(":", "")
    return output_dir / f"clip_{index + 1}_{start}-{end}_{uuid.uuid4().hex[:12]}.mp4"


def save_render_timeline(
    clip_path: Path,
    resolved: RenderRanges,
    report: Dict[str, Any],
    placements: Optional[List[Dict[str, Any]]],
) -> None:
    """Persist the ranges, cutaways and caption position that made it into the file."""
    from .media.ffmpeg import output_offsets_for_ranges

    offsets = resolved.output_offsets or output_offsets_for_ranges(resolved.keep_ranges)
    save_clip_source_ranges(clip_path, resolved.keep_ranges, offsets)
    save_clip_broll(clip_path, placements if report.get("broll_applied") else [])
    if report.get("caption_y") is not None:
        save_clip_caption_settings(clip_path, {"position_y": report["caption_y"], "position_is_center": True})


def rendered_clip_info(
    index: int,
    clip_path: Path,
    segment: Dict[str, Any],
    resolved: RenderRanges,
    duration: float,
    fx_meta: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """The same clip record for initial generation and regeneration."""
    return {
        "clip_id": index + 1,
        "filename": clip_path.name,
        "path": str(clip_path),
        "start_time": segment["start_time"],
        "end_time": segment["end_time"],
        "duration": duration,
        "text": resolved.text,
        "relevance_score": segment["relevance_score"],
        "reasoning": segment["reasoning"],
        "virality_score": segment.get("virality_score", 0),
        "hook_score": segment.get("hook_score", 0),
        "engagement_score": segment.get("engagement_score", 0),
        "value_score": segment.get("value_score", 0),
        "shareability_score": segment.get("shareability_score", 0),
        "hook_type": segment.get("hook_type"),
        "hook_title": segment.get("hook_title"),
        "keep_ranges": resolved.keep_ranges,
        "output_offsets": resolved.output_offsets,
        "group_output_starts": resolved.group_output_starts,
        **({"fx_meta": fx_meta} if fx_meta is not None else {}),
    }


_DEFAULT_CREATE_OPTIMIZED_CLIP = create_optimized_clip


def create_clips_from_segments(
    video_path: Path,
    segments: List[Dict[str, Any]],
    output_dir: Path,
    font_family: Optional[str] = None,
    font_size: Optional[int] = None,
    font_color: Optional[str] = None,
    caption_template: str = "default",
    output_format: str = "vertical",
    add_subtitles: bool = True,
    cleanup_settings: Optional[Dict[str, Any]] = None,
    max_clip_seconds: float = 60.0,
    fx_enabled: bool = False,
    max_short_side: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Create optimized video clips from segments with template support.

    ``fx_enabled`` (dynamic edits re-render): a segment carrying ``edit_fx`` (a plan
    ``VideoService.create_video_clips`` already resolved, with ``fx_words``,
    ``fx_reaction_files`` and an optional ``face_track``) renders through the fx
    chain and records its FX sidecar keys. This function never plans: no
    resolver, no beat model.
    """
    logger.info(
        f"Creating {len(segments)} clips subtitles={add_subtitles} template '{caption_template}'"
    )

    output_dir.mkdir(parents=True, exist_ok=True)

    def _render_one(item: Tuple[int, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        i, segment = item
        try:
            logger.info(
                f"Processing segment {i + 1}: start='{segment.get('start_time')}', end='{segment.get('end_time')}'"
            )

            start_seconds, end_seconds = segment_bounds(segment)

            duration = end_seconds - start_seconds
            logger.info(
                f"Segment {i + 1} duration: {duration:.1f}s (start: {start_seconds}s, end: {end_seconds}s)"
            )

            if duration <= 0:
                logger.warning(
                    f"Skipping clip {i + 1}: invalid duration {duration:.1f}s (start: {start_seconds}s, end: {end_seconds}s)"
                )
                return None

            clip_path = clip_output_path(output_dir, i, segment)

            # A planned (workflow) clip carries its own cap; highlights use the preset's.
            resolved = resolve_render_ranges(
                video_path,
                segment,
                cleanup_settings,
                float(segment.get("max_seconds") or max_clip_seconds),
            )
            keep_ranges = resolved.keep_ranges
            output_offsets = resolved.output_offsets
            start_seconds, end_seconds = resolved.bounds

            layout_report: Dict[str, Any] = {}
            point_labels = point_labels_for(segment.get("workflow_meta"), resolved.group_output_starts)
            fx_input = _segment_fx_input(segment) if fx_enabled else None
            success = create_optimized_clip(
                video_path,
                start_seconds,
                end_seconds,
                clip_path,
                add_subtitles,
                font_family,
                font_size,
                font_color,
                caption_template,
                output_format,
                keep_ranges,
                hook_title=burned_hook_title(segment),
                extend_to_sentence=False,
                layout_report=layout_report,
                broll_overlays=segment.get("broll_overlays"),
                **({"output_offsets": output_offsets} if output_offsets is not None else {}),
                **({"point_labels": point_labels} if point_labels else {}),
                **({"fx": fx_input} if fx_input is not None else {}),
                **({"logo": segment["logo"]} if segment.get("logo") else {}),
                **({"max_short_side": max_short_side} if max_short_side else {}),
            )

            if not success:
                logger.error(f"Failed to create clip {i + 1}")
                return None

            save_render_timeline(clip_path, resolved, layout_report, segment.get("broll"))
            fx_meta = None
            if fx_input is not None:
                fx_meta = save_fx_render(
                    clip_path,
                    style=segment.get("edit_style") or {},
                    beats=segment.get("edit_beats"),
                    report=layout_report,
                    template=caption_template,
                )
            else:
                save_clip_vertical_layout(clip_path, layout_report.get("vertical_layout"))
            if fx_input is None and fx_enabled:
                # Re-rendered legacy (explicit off + legacy template): the new sidecar carries no FX keys.
                from .clip_source_map import clear_clip_edit_fx

                clear_clip_edit_fx(clip_path)
            # Crossfades overlap neighbouring ranges, so the file is
            # shorter than the kept source; store what actually plays.
            cleaned_duration = rendered_clip_duration(clip_path, keep_ranges, output_offsets)
            clip_info = rendered_clip_info(i, clip_path, segment, resolved, cleaned_duration, fx_meta)
            logger.info(f"Created clip {i + 1}: {cleaned_duration:.1f}s")
            return clip_info

        except Exception as e:
            logger.error(f"Error processing clip {i + 1}: {e}")
            return None

    indexed = list(enumerate(segments))
    try:
        concurrency = max(1, int(getattr(get_config(), "clip_render_concurrency", 2)))
    except Exception:
        concurrency = 2
    workers = min(len(indexed), concurrency)
    if workers > 1 and create_optimized_clip is _DEFAULT_CREATE_OPTIMIZED_CLIP:
        with ContextPool(max_workers=workers) as pool:
            rendered = list(pool.map(_render_one, indexed))
    else:
        rendered = [_render_one(item) for item in indexed]
    clips_info = [info for info in rendered if info is not None]

    logger.info(f"Successfully created {len(clips_info)}/{len(segments)} clips")
    return clips_info


def get_available_transitions() -> List[str]:
    """Get list of available transition video files."""
    transitions_dir = Path(__file__).parent.parent / "transitions"
    if not transitions_dir.exists():
        logger.warning("Transitions directory not found")
        return []

    transition_files = []
    for file_path in transitions_dir.glob("*.mp4"):
        transition_files.append(str(file_path))

    logger.info(f"Found {len(transition_files)} transition files")
    return transition_files


def create_clips_with_transitions(
    video_path: Path,
    segments: List[Dict[str, Any]],
    output_dir: Path,
    font_family: Optional[str] = None,
    font_size: Optional[int] = None,
    font_color: Optional[str] = None,
    caption_template: str = "default",
    output_format: str = "vertical",
    add_subtitles: bool = True,
    cleanup_settings: Optional[Dict[str, Any]] = None,
    max_clip_seconds: float = 60.0,
    fx_enabled: bool = False,
    max_short_side: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Create standalone video clips without inter-clip transitions.

    Kept as a backward-compatible wrapper for older call sites.
    """
    logger.info(
        f"Creating {len(segments)} standalone clips subtitles={add_subtitles} template '{caption_template}'"
    )
    logger.info(
        "Inter-clip transitions are disabled for standalone SupoClip exports"
    )
    return create_clips_from_segments(
        video_path,
        segments,
        output_dir,
        font_family,
        font_size,
        font_color,
        caption_template,
        output_format,
        add_subtitles,
        cleanup_settings,
        max_clip_seconds=max_clip_seconds,
        **({"fx_enabled": True} if fx_enabled else {}),
        **({"max_short_side": max_short_side} if max_short_side else {}),
    )


def get_video_transcript_with_assemblyai(path: Path) -> str:
    """Backward compatibility wrapper."""
    return get_video_transcript(path)


def create_9_16_clip(
    video_path: Path,
    start_time: float,
    end_time: float,
    output_path: Path,
    subtitle_text: str = "",
) -> bool:
    """Backward compatibility wrapper."""
    return create_optimized_clip(
        video_path, start_time, end_time, output_path, add_subtitles=bool(subtitle_text)
    )
