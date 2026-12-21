"""
Caption template definitions for animated subtitles.
Each template defines styling and animation properties for different caption styles.

Newer styling fields (all optional, read with .get() in the renderer so older
templates keep working):
  - word_pop:           scale the active karaoke word up with a spring (bool)
  - emoji:              inject contextual emojis next to keywords (bool)
  - emphasis_color:     colour for emphasised power/keyword words (hex or None)
  - word_box:           draw a filled "pill" behind the active word (bool)
  - word_box_color:     colour of that pill (hex, supports 8-digit alpha)
  - uppercase:          force caption text to uppercase (bool)
  - max_words_per_line: words shown per caption line (int)
  - glow:               soft neon glow on the text outline (bool)
"""

from typing import Any, Dict

TEMPLATE_DEFAULTS: Dict[str, Any] = {
    "font_color": "#FFFFFF",
    "highlight_color": "#FFE000",
    "emphasis_color": None,
    "stroke_color": "#000000",
    "stroke_width": 3,
    "background": False,
    "background_color": None,
    "word_box": False,
    "word_box_color": None,
    "animation": "karaoke",
    "word_pop": True,
    "emoji": True,
    "uppercase": False,
    "shadow": True,
    "glow": False,
    "max_words_per_line": 4,
    "position_y": 0.80,
}


CAPTION_TEMPLATES: Dict[str, Dict[str, Any]] = {
    "default": {
        **TEMPLATE_DEFAULTS,
        "name": "Default",
        "description": "Punchy word-by-word captions with a pop highlight and emojis",
        "font_family": "THEBOLDFONT",
        "font_size": 32,
        "emphasis_color": "#FFE000",  # Power/keyword words pop in the same accent
    },
    "hormozi": {
        **TEMPLATE_DEFAULTS,
        "name": "Hormozi",
        "description": "Bold green highlight with a pill behind the active word",
        "font_family": "THEBOLDFONT",
        "font_size": 32,
        "highlight_color": "#00FF66",  # Bright green
        "emphasis_color": "#FFE000",
        "stroke_width": 4,
        "word_box": True,
        "word_box_color": "#00BF49",  # Green pill behind active word
        "uppercase": True,
        "max_words_per_line": 3,
        "position_y": 0.74,
    },
    "mrbeast": {
        **TEMPLATE_DEFAULTS,
        "name": "MrBeast",
        "description": "Large yellow text with red pop highlights and emojis",
        "font_family": "THEBOLDFONT",
        "font_size": 34,
        "font_color": "#FFFF00",  # Yellow
        "highlight_color": "#FF2D2D",  # Red
        "emphasis_color": "#FFFFFF",
        "stroke_width": 5,
        "uppercase": True,
        "max_words_per_line": 3,
        "position_y": 0.70,
    },
    "minimal": {
        **TEMPLATE_DEFAULTS,
        "name": "Minimal",
        "description": "Clean, subtle captions with a soft background",
        "font_family": "TikTokSans-Regular",
        "font_size": 26,
        "highlight_color": "#FFFFFF",
        "stroke_color": None,
        "stroke_width": 0,
        "background": True,
        "background_color": "#00000080",  # 50% transparent black
        "animation": "fade",
        "word_pop": False,
        "emoji": False,
        "shadow": False,
        "max_words_per_line": 6,
        "position_y": 0.82,
    },
    "tiktok": {
        **TEMPLATE_DEFAULTS,
        "name": "TikTok",
        "description": "TikTok-style with pink pop highlights",
        "font_family": "TikTokSans-Bold",
        "font_size": 28,
        "highlight_color": "#FE2C55",  # TikTok pink
        "emphasis_color": "#FE2C55",
        "position_y": 0.78,
    },
    "neon": {
        **TEMPLATE_DEFAULTS,
        "name": "Neon",
        "description": "Glowing neon text with magenta highlights",
        "font_family": "THEBOLDFONT",
        "font_size": 30,
        "font_color": "#00FFFF",  # Cyan
        "highlight_color": "#FF00FF",  # Magenta
        "emphasis_color": "#FF00FF",
        "stroke_color": "#002A6B",  # Dark blue
        "stroke_width": 2,
        "emoji": False,
        "shadow": False,
        "glow": True,
        "position_y": 0.76,
    },
    "podcast": {
        **TEMPLATE_DEFAULTS,
        "name": "Podcast",
        "description": "Professional podcast-style captions",
        "font_family": "TikTokSans-Regular",
        "font_size": 28,
        "highlight_color": "#FFB800",  # Warm gold
        "emphasis_color": "#FFB800",
        "stroke_color": "#1A1A1A",
        "stroke_width": 2,
        "background": True,
        "background_color": "#1A1A1ACC",  # Dark semi-transparent
        "word_pop": False,
        "emoji": False,
        "shadow": False,
        "max_words_per_line": 5,
    },
}


_FX_DEFAULTS = {
    **TEMPLATE_DEFAULTS,
    "font_size": 30,
    "emoji": False,
    "max_words_per_line": 3,
    "position_y": 0.78,
    "fx": True,
    "needs_face": False,
    "needs_matte": False,
}


# Animated caption styles for dynamic edits. fx-core draws them (base captions plus the template's accent
# variants, docs/dynamic-edits.md); libass never does. They live apart from CAPTION_TEMPLATES so every place that
# lists or validates the legacy templates (the default /caption-templates response, AI edit, the studio's caption
# looks) keeps showing only those seven unless it asks for these explicitly.
#
# Each entry carries every legacy key, so code that only knows legacy templates still reads a sensible look, plus
# keys that exist only here:
#   - fx:           True
#   - ass_fallback: the legacy template whose ASS captions replace this style when a clip renders without fx-core
#   - needs_face:   its accents follow the face track
#   - needs_matte:  its accents sit behind the person (a person matte)
# highlight_color is the template's accent. emoji stays False: emoji are atlas sprites drawn by fx-core, and the
# ASS fallback never injects libass emoji.
FX_CAPTION_TEMPLATES_DICT: Dict[str, Dict[str, Any]] = {
    "marker_circle": {
        **_FX_DEFAULTS,
        "hidden": True,  # unlisted (rendered for stored tasks only)
        "name": "Marker Circle",
        "description": "Clean captions with hand-drawn circles, underlines and arrows on the key words",
        "font_family": "TikTokSans-Bold",
        "highlight_color": "#FF3B30",  # Red marker
        "emphasis_color": "#FF3B30",
        "animation": "pop",
        "ass_fallback": "default",
    },
    "emoji_drop": {
        **_FX_DEFAULTS,
        "name": "Emoji Drop",
        "description": "Words appear as they're spoken, with an emoji under the key moments",
        "font_family": "Poppins-ExtraBold",
        "highlight_color": "#FFD23F",  # Warm yellow
        "emphasis_color": "#FFD23F",
        "animation": "none",
        "position_y": 0.55,
        "ass_fallback": "tiktok",
    },
    "slam": {
        **_FX_DEFAULTS,
        "hidden": True,  # unlisted (rendered for stored tasks only)
        "name": "Slam",
        "description": "Huge keywords slam onto the screen with a punch",
        "font_family": "THEBOLDFONT",
        "font_size": 34,
        "emphasis_color": "#FFE000",
        "stroke_width": 4,
        "animation": "pop",
        "uppercase": True,
        "position_y": 0.74,
        "ass_fallback": "mrbeast",
    },
    "behind_head": {
        **_FX_DEFAULTS,
        "name": "Behind Head",
        "description": "One giant word appears behind the speaker on the big moments",
        "font_family": "TikTokSans-Bold",
        "font_size": 28,
        "highlight_color": "#FFD54A",  # Soft gold
        "emphasis_color": "#FFD54A",
        "stroke_color": None,
        "stroke_width": 0,
        "animation": "fade",
        "word_pop": False,
        "max_words_per_line": 4,
        "position_y": 0.55,
        "ass_fallback": "minimal",
        "needs_face": True,
        "needs_matte": True,
    },
    "stat_counter": {
        **_FX_DEFAULTS,
        "hidden": True,  # unlisted (rendered for stored tasks only)
        "name": "Stat Counter",
        "description": "Spoken numbers count up on screen and stamp into place",
        "font_family": "Poppins-ExtraBold",
        "highlight_color": "#00E676",  # Money green
        "emphasis_color": "#00E676",
        "stroke_color": None,
        "stroke_width": 0,
        "animation": "pop",
        "max_words_per_line": 4,
        "ass_fallback": "hormozi",
    },
    "kinetic_stack": {
        **_FX_DEFAULTS,
        "hidden": True,  # unlisted (rendered for stored tasks only)
        "name": "Kinetic Stack",
        "description": "The hook stacks up the screen in bold rows of mixed sizes",
        "font_family": "THEBOLDFONT",
        "font_size": 32,
        "emphasis_color": "#FFE000",
        "stroke_width": 4,
        "animation": "bounce",
        "uppercase": True,
        "position_y": 0.74,
        "ass_fallback": "mrbeast",
    },
    "decode_glitch": {
        **_FX_DEFAULTS,
        "hidden": True,  # unlisted (rendered for stored tasks only)
        "name": "Decode Glitch",
        "description": "Letters scramble and lock into place with a digital glitch",
        "font_family": "TikTokSans-Bold",
        "font_size": 28,
        "highlight_color": "#00F0FF",  # Electric cyan
        "emphasis_color": "#00F0FF",
        "stroke_width": 2,
        "animation": "fade",
        "word_pop": False,
        "uppercase": True,
        "ass_fallback": "neon",
    },
    "highlighter_swipe": {
        **_FX_DEFAULTS,
        "name": "Highlighter",
        "description": "Words appear as they're spoken; the key word lands in a solid colour box",
        "font_family": "Poppins-ExtraBold",
        "highlight_color": "#34FD87",  # Keyword box (Bold); the look picks yellow at Subtle and Max
        "emphasis_color": "#34FD87",
        "stroke_color": None,
        "stroke_width": 0,
        "background": True,
        "background_color": "#170904D9",  # Dark pill behind the words (Bold)
        "animation": "none",
        "word_pop": False,
        "shadow": False,
        "position_y": 0.55,
        "ass_fallback": "minimal",
    },
    "face_doodles": {
        **_FX_DEFAULTS,
        "hidden": True,  # unlisted (rendered for stored tasks only)
        "name": "Face Doodles",
        "description": "Hand-drawn sparkles, horns and arrows that follow the speaker's face",
        "font_family": "TikTokSans-Bold",
        "highlight_color": "#FFD23F",  # Warm yellow
        "emphasis_color": "#FFD23F",
        "ass_fallback": "default",
        "needs_face": True,
    },
}


def get_template(template_name: str) -> Dict[str, Any]:
    """Get a caption template by name, returns default if not found.

    Legacy ids come from ``CAPTION_TEMPLATES`` exactly as before; the animated (dynamic edits) ids come from
    ``FX_CAPTION_TEMPLATES_DICT``. Anything else is the default template.
    """
    template = CAPTION_TEMPLATES.get(template_name) or FX_CAPTION_TEMPLATES_DICT.get(
        template_name, CAPTION_TEMPLATES["default"]
    )
    return template.copy()


def get_all_templates() -> Dict[str, Dict[str, Any]]:
    """Get all available caption templates."""
    return CAPTION_TEMPLATES


def get_template_names() -> list:
    """Get list of all template names."""
    return list(CAPTION_TEMPLATES.keys())


def _template_requires(template: Dict[str, Any]) -> list:
    """What an animated template needs from the picture: a face track, a person matte, or nothing."""
    if template.get("needs_matte"):
        return ["matte"]
    if template.get("needs_face"):
        return ["face"]
    return []


def get_template_info(include_fx: bool = False) -> list:
    """Get list of template info for API response.

    The legacy list is unchanged. ``include_fx`` appends the listed animated templates (``fx: true`` plus what
    they ``require``); only callers that already know the user can make dynamic edits pass it. Unlisted animated
    templates (``hidden: True``) are never listed, but ``get_template`` still resolves them for stored tasks.
    """
    templates = CAPTION_TEMPLATES
    if include_fx:
        templates = templates | FX_CAPTION_TEMPLATES_DICT

    info = []
    for name, template in templates.items():
        if template.get("hidden"):
            continue
        entry = {
            "id": name,
            "name": template["name"],
            "description": template["description"],
            "animation": template["animation"],
            "font_family": template["font_family"],
            "font_size": template["font_size"],
            "font_color": template["font_color"],
            "highlight_color": template["highlight_color"],
        }
        if template.get("fx"):
            entry.update(fx=True, requires=_template_requires(template))
        info.append(entry)
    return info
