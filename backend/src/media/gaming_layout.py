"""Gaming mode: a vertical layout for gameplay footage (docs/gaming-mode.md).

A gameplay recording is recognised by what a game draws on top of its world: HUD
elements that stay in place while almost every other pixel changes. The streamer's
camera is a fixed rectangle with a face in it. From those the clip is composed as
facecam panel (top) over a gameplay panel cropped to the middle of the screen, with
the HUD elements the crop would lose cut out and placed back on the panel edges.

Everything here is deterministic computer vision on ~90 small frames of the clip.
``choose_gaming_layout`` returns None whenever the evidence is weak; the caller then
keeps the layout it would have used anyway. ``GAMING_LAYOUT=off`` (the default)
never reaches the analysis there. A clip whose owner asked for a split screen is
measured whatever the switch says (``media/split_camera.py``).
"""

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
import logging
import math
import os
import subprocess

import cv2
import numpy as np

from ..edit_fx import env as fx_env
from .framing_report import foreground
from .common import HOOK_TITLE_SECONDS, UPSCALE_SHARPEN_FILTER
from .ffmpeg import clamp_even, round_to_even

logger = logging.getLogger(__name__)

Box = Tuple[float, float, float, float]

GAMING_LAYOUT_ENV = "GAMING_LAYOUT"
GAMING_LAYOUT_MODES = ("off", "auto")

CANVAS_W, CANVAS_H = 1080, 1920

# --- Sampling ---------------------------------------------------------------
PROC_WIDTH = 960
MAX_SAMPLES = 90
MAX_SAMPLE_FPS = 3.0
MIN_SAMPLES = 16

# --- Evidence (all on the PROC_WIDTH frame) -----------------------------------
EDGE_MAGNITUDE = 90.0          # Sobel magnitude that counts as an edge
LINE_MAGNITUDE = 60.0          # one-direction Sobel response for straight borders
CHANGE_DIFF = 6.0              # grey-level change between two samples that counts as "changed"
HUD_PERSISTENCE = 0.6          # an edge present in this share of samples is drawn by the game or the stream
LINE_PERSISTENCE = 0.5
PATIENT_LINE_PERSISTENCE = 0.35  # second look for a camera border, see find_facecam_rect
PATIENT_MAX_FACE_WIDTHS = 13     # ... and the widest camera it accepts, in face widths (8 on the first look)
PATIENT_OUTSIDE_CHANGE = 0.2     # mean change rate around the rectangle: the game has to move
PATIENT_CALM_RATIO = 0.6         # ... and the inside changes at most this much of that
QUIET_LINE_STEP = 2.0           # grey levels across a border in the average of a still picture, see find_quiet_facecam
QUIET_LINE_STANDOUT = 1.8       # ... and this many times the steps around it: texture is not a border
QUIET_SIDE_COVERAGE = 0.8       # of each side; measured on a dark camera over a dark room: 0.87-0.99
QUIET_MAX_OUTSIDE_CHANGE = 0.03 # mean change rate right around the camera: the picture stands still there
QUIET_EDGE_RATIO = 0.35         # or: how much of the change around the camera its own edge may have (measured 0.16)
QUIET_EDGE_REACH = 0.06         # a camera sits at the edge of the frame; a doorway behind somebody rarely does
CHANGE_STEP = 0.3              # jump in the change rate across a camera border without a drawn line
MOVING_CHANGE_RATE = 0.25      # a pixel that changed in a quarter of the sample pairs belongs to moving footage

# --- Classification -----------------------------------------------------------
MIN_MOVING_FRACTION = 0.5      # measured: gameplay 0.76-0.96, podcast 0.11-0.19, screen recordings 0.0
# With a camera inset a game may stand still (a menu, the map, a phone in the character's hand): production
# clips refused as static with a camera measured 0.16-0.5. Slides and screen recordings stay below 0.1.
MIN_MOVING_FRACTION_WITH_FACECAM = 0.15
# Below that the picture stands still (a page on the character's phone, a pause menu, but also slides with a
# webcam). The camera goes on top and the part of the picture that carries detail is shown below it, whole.
STILL_DETAIL_PERSISTENCE = 0.6
STILL_FOCUS_QUANTILES = (0.02, 0.98)
STILL_FOCUS_PAD = 0.03
STILL_ACTIVITY_RATE = 0.05     # a pixel that changed in this share of sample pairs: text scrolling, a cursor
STILL_ACTIVITY_MIN_AREA = 0.004  # of the frame: less is a clock or a counter, not what the picture is about
STILL_WINDOW_ASPECT = 0.8      # width of the part the panel shows at full height, of the picture's height
STILL_SUBJECT_SHARE = 0.75     # of what changes: inside that part it is the picture's subject
STILL_FLAT_STEP = 0.25         # grey levels between neighbours at most: one flat colour, as a page or a menu has it
STILL_LIT = 24.0               # darker than this, everything is flat
STILL_PAGE_FLAT_SHARE = 0.3    # of the lit picture; measured: game scenes and film 0.00-0.15, pages and apps 0.51-0.85
STILL_TEXT_ZONE = 0.8          # subtitles run below this height; a crop that would cut them ends above them
STILL_SUBJECT_DETAIL = 0.7      # ... when it also holds this much of its fair share of the picture's lines
# A camera over a picture that hardly moves must show a small head: a speaker filmed in front of a window
# or a shelf has a rectangle around the face too, and a face several times larger.
CALM_PICTURE_FACE_MAX_AREA = 0.02  # camera heads measured up to 1.7 %; a speaker in a medium shot starts around 2.5 %

# Side-by-side comparisons (two games, before and after): a divider down the middle of the screen
SPLIT_LINE_BAND = 0.006        # of the width, either side of the centre
SPLIT_LINE_COVERAGE = 0.75     # of the height one straight line must cover in a sample (splits 0.8-1.0, gameplay <= 0.5)
SPLIT_MIN_FRACTION = 0.2       # of the clip
SPLIT_LINE_MAX_SPREAD = 24.0   # grey levels between the 10th and 90th percentile along the divider: it is one flat colour
SPLIT_MIN_SECONDS = 1.5
SPLIT_PANEL_H = 960            # each half fills half of the canvas
SPLIT_GAP = 0.012              # of the width, left out on either side of the centre: the divider itself
SPLIT_CROP_DOWN = 0.85         # where the crop sits between the top (0) and the bottom (1) of the picture
MIN_HUD_REGIONS = 3            # without a facecam
MIN_HUD_REGIONS_WITH_FACECAM = 1
MIN_ANCHORED_HUD_REGIONS = 2   # without a camera or a crosshair: elements that sit at the frame's edge ...
HUD_ANCHOR_REACH = 0.02        # ... within this much of it (HUD elements measure 0.3-1.4 %; map labels 2.7 % and up)
MIN_HUD_EDGE_FRACTION = 0.004  # persistent edge pixels outside the facecam, as a share of the frame
MAX_OUTSIDE_FACE_RATE = 0.25   # samples with a real face outside the facecam: a vlog, an interview, a reaction
OUTSIDE_FACE_MIN_AREA = 0.004
MIN_VALID_FRACTION = 0.7       # share of the clip in which the stream layout is the detected one
MIN_VALID_FRACTION_WITH_FACECAM = 0.35  # streams hide the camera during cutscenes; those spans fill the frame
VALID_SAMPLE_SCORE = 0.45
# A HUD drawn without a backing is faint over a dark road or in motion blur: its edges score between this and
# VALID_SAMPLE_SCORE (measured 0.34-0.39) while it is on screen all the time. Such a sample is decided by the
# clear samples around it. Below this the HUD is gone (a menu, a cutscene).
FAINT_SAMPLE_SCORE = 0.25
MIN_FALLBACK_SECONDS = 1.5
REFINE_FPS = 30
REFINE_MAX_REACH = 1.5         # seconds decoded either side of a sampled switch, whatever the clip length

# --- HUD regions ---------------------------------------------------------------
HUD_MERGE_FRAC = 0.019         # persistent edges closer than this (of the width) are one element
HUD_MIN_EDGE_PIXELS = 30
HUD_MIN_DENSITY = 0.06         # persistent edge pixels per box pixel; measured 0.07-0.44 on real HUD boxes
HUD_MAX_AREA = 0.12
HUD_MAX_W, HUD_MAX_H = 0.75, 0.5
HUD_CENTER_BOX = 0.2           # half-size of the central box that holds the world, not the HUD
HUD_PAD_FRAC = 0.006
CROSSHAIR_RADIUS = 0.03
CROSSHAIR_MAX_SIZE = 0.07

# --- Facecam -------------------------------------------------------------------
FACE_MIN_AREA, FACE_MAX_AREA = 0.0003, 0.05
FACECAM_MIN_PRESENCE = 0.5
FACECAM_SELDOM_PRESENCE = 0.12  # a face seen this seldom still marks a camera whose border is always there
FACECAM_SELDOM_BORDER = 0.7
FACE_TRACK_MIN_SAMPLES = 5     # detections before a spot counts as a recurring face
MIN_CAMERA_MOTION = 0.03       # share of the camera rectangle that moves: a logo or an avatar never does
VIRTUAL_CAMERA_WIDTH = 4.2     # a keyed-out streamer has no rectangle: one is drawn around the head, in face widths
VIRTUAL_CAMERA_ABOVE, VIRTUAL_CAMERA_BELOW = 0.7, 1.4  # ... and in face heights above and below the face
VIRTUAL_CAMERA_FACE_MAX_AREA = 0.02  # a larger still face is a person filmed, not an inset
# A head whose chin sits at the bottom of the picture was pasted there (someone filmed has a body below the face),
# so over a HUD it may be larger. Measured on duo streams: 2.1-2.7 % of the frame, chin at 93-95 % of the height.
KEYED_LOW_CHIN = 0.9
KEYED_LOW_FACE_MAX_AREA = 0.035
# Streamers side by side without a camera rectangle share one. A companion head is there for a good part of the
# clip, on the same row (centres within KEYED_GROUP_ROW of the taller head's height), of a like size (heights
# within KEYED_GROUP_SIZE of each other) and close (the gap is at most KEYED_GROUP_GAP widths of the wider head).
KEYED_GROUP_MIN_PRESENCE = 0.3
KEYED_GROUP_ROW = 0.6
KEYED_GROUP_SIZE = 2.0
KEYED_GROUP_GAP = 1.5
# A face is a picture (a logo, an avatar) when hardly any of it ever changes. Measured over 30 samples: a
# streamer sitting still 0.60-1.0 of the face box, pictures 0.0-0.13. Fewer samples cannot tell a calm moment
# from a picture, and the face counts as a person.
FACE_PIXEL_CHANGE_RATE = 0.05  # a face pixel that changed in this share of the sample pairs
MIN_FACE_MOTION = 0.3          # share of the face box made of such pixels
FACE_MOTION_MIN_SAMPLES = 30
# A pictured face (channel logo, drawn avatar) over gameplay is lifted out as a sticker and set at the top.
STICKER_REACH = (3.0, 2.0, 6.0)   # how far the picture may extend from the face: sideways, up, down (face sizes)
STICKER_MAX_FACE_AREAS = 30.0     # its box, in face boxes: an avatar to the waist is about 20, a HUD panel more
STICKER_GRID = 44                 # cells along the longer side of the cut-out mask
STICKER_MAX_BOXES = 260           # mask rectangles in the filter graph; a busier mask is not used
STICKER_WIDTH = 0.2               # of the canvas
STICKER_MAX_SCALE = 1.6
STICKER_TOP, STICKER_SIDE = 0.06, 0.035   # where it sits, of the canvas height and width
STICKER_FROM_SECONDS = HOOK_TITLE_SECONDS + 0.2   # the hook title has the top of the frame until then
# The hook title is drawn on the seam under the camera (at the top of the frame without one), which is where the
# game's top elements are pasted. A cut-out within this much of the canvas height below the title's row waits
# until the title has gone, so the title is never printed on the game's own text.
HOOK_TITLE_REACH = 0.14
HOOK_TITLE_TOP = 0.11            # the title's top edge without a camera panel
KEYED_FREE_FACE_AREA = 0.006   # a keyed-out head larger than this sits at the edge of the frame, see keyed_streamer
KEYED_EDGE_REACH = 0.03        # ... within this much of it (of the frame's width and height)
HOST_MIN_PRESENCE = 0.9        # someone filmed is there for the whole clip; a game character comes and goes
HOST_MIN_SIZE = 1.4            # ... and is clearly larger than the camera's face (of its height)
HOST_HUD_REGIONS = 2           # persistent elements that make a HUD; over one, a larger face is a character

# Several cameras in one clip (a compilation, a streamer who resizes the camera)
MAX_CAMERA_LAYOUTS = 4
SEGMENT_MIN_SECONDS = 2.5      # a camera on screen for less keeps the full-frame fallback
SEGMENT_MIN_RUN_SAMPLES = 3    # a shorter run of one camera between two others is a stray detection
SEGMENT_MAX_SAMPLE_FPS = 8.0
CUT_SEARCH_SECONDS = 2.5       # two cameras this close together are separated by a hard cut, found frame by frame
SEGMENT_MIN_GAIN = 0.1         # of the clip: what several layouts must add over one to be used
FACECAM_MAX_AREA = 0.16
FACECAM_MIN_WIDTH = 0.06       # of the frame: the portrait of a game's character beside its health is smaller than any camera
FACECAM_SIDE_COVERAGE = 0.7
FACECAM_CLEAN_COVERAGE = 0.92
CAM_DECORATION_REACH = 0.045   # of the width: how far above or below the camera its own decorations sit
FACECAM_INSET = 4              # proc pixels trimmed from each side: drawn camera frames are a few pixels thick

# --- A vertical picture inside a landscape file ---------------------------------
# A phone stream re-uploaded as 16:9 is a portrait picture between two black bars: camera, game and overlays are
# already where the streamer put them for a vertical screen. Composed again it shows the camera twice and the game
# between the bars; it is shown whole instead.
BAR_BLACK_MAX = 10             # grey level at or below which a pixel is bar (compression noise 0-3; a dark scene 15+)
BAR_SUPPORT = 0.95             # share of the lit samples in which a bar column or row is black from end to end
BAR_LIT_SHARE = 0.02           # a sample with fewer pixels above black says nothing about bars (a fade)
SIDE_BAR_MIN = 0.1             # of the width, each side: less is a soft edge or a dark scene's border
ROW_BAR_MIN = 0.04             # of the height: a strip above or below the picture that goes with the side bars
# A bar ends on the picture's edge, a straight line from top to bottom. In the first columns of picture beside it
# (this share of the width) at least this share of the pixels is lit, in this share of the samples, and the very
# first column is lit about as much as those behind it. Black that fades into what is lit is the dark of the scene
# itself: a speaker on a black stage, a spotlight, a night sky.
BAR_EDGE_COLUMNS = 0.02
BAR_EDGE_MIN_LIT = 0.2
BAR_EDGE_SUPPORT = 0.5
BAR_EDGE_STRAIGHT = 0.6
# Scaling rings a faint line or two into the bar beside a bright edge: columns or rows this much darker than the
# picture's own, at most this many, still belong to the bar.
BAR_RING_LEVEL = 0.25
BAR_RING_REACH = 3
PORTRAIT_PICTURE_MAX_ASPECT = 0.7   # width per height of the picture: 9:16 is 0.56, 2:3 is 0.67; 3:4 (0.75) is not
PORTRAIT_PICTURE_MIN_WIDTH = 0.12   # of the frame's width: a narrower strip is not a picture
PICTURE_COVER_TOLERANCE = 0.04      # a picture this close to 9:16 fills the canvas; any other is fitted on black
# The hook title keeps off the streamer's face. A camera across the top of the picture (at least this much of its
# width, at most this much of its height, this close to its top edge) has the title end on the seam under it,
# where the recomposed layouts put it; the stream's own labels start below that seam.
PICTURE_CAMERA_MIN_WIDTH = 0.6
PICTURE_CAMERA_MAX_HEIGHT = 0.5
PICTURE_CAMERA_TOP = 0.1
PICTURE_HOOK_ABOVE_SEAM = 0.035     # of the canvas height: from the seam up to the title's centre
PICTURE_HOOK_BELOW_FACE = 0.05      # ... and from the chin down to it, when the camera's own edge is not known

# --- Layout --------------------------------------------------------------------
FACECAM_PANEL_MIN, FACECAM_PANEL_MAX = 520, 680
BOARD_CAMERA_MAX = 860       # ... beside a board that is shown whole
GAMEPLAY_ONLY_HEIGHT = 1920    # the gameplay panel when there is no facecam
HUD_VISIBLE_IN_CROP = 0.9      # a HUD element this much inside the crop needs no cut-out
HUD_VISIBLE_CENTERED = 0.5     # ... for a bar centred on the screen: its middle is what matters
HUD_SIDE_BAND = (0.36, 0.68)   # side elements at mid height are chat and notifications: left out
HUD_MAX_SCALE = 1.3
HUD_MIN_SCALE_FACTOR = 0.6
HUD_MAX_PANEL_COVER = 0.34
# Where the game is played: a follow camera keeps the car or the character in the middle of the screen, below
# its centre, and a shooter its crosshair. No cut-out reaches into this part of the gameplay panel.
ACTION_HALF_WIDTH = 0.2        # of the canvas width, either side of the centre
ACTION_ROWS = (0.3, 0.88)      # of the gameplay panel's height
GUTTER_MARGIN = 8              # canvas pixels between a cut-out beside the action and the frame edge, or the action
# A cut-out beside the action is made as narrow as that strip. It is never smaller than it would be with the whole
# screen fitted across the canvas (this many times that size): below that its labels cannot be read.
HUD_MIN_FIT_SCALE = 1.0
HUD_MAX_SLIDE = 0.2            # of the panel's height: how far a cut-out moves up or down to clear action or captions
HUD_MIN_GAP = 0.08             # of the canvas width, between two cut-outs: closer, they read as one slab across the picture
CROP_SHIFT_MAX = 0.1
# A camera away from the corners reaches into the middle crop, and a slide of CROP_SHIFT_MAX does not free it: half a
# face stood at the edge of the game. Then the crop slides as far as the middle of the screen stays this far inside it
# (of its width or height), or takes only the rows above or below the camera, at least this much of the height.
CROP_CENTRE_MARGIN = 0.12
CROP_MIN_ROWS = 0.55
CAMERA_FRAME = 8               # proc pixels around the measured camera (trimmed by FACECAM_INSET) that are still its frame
HUD_SEED_PERSISTENCE = 0.35    # beside a camera, a HUD on screen for this much of the clip is one, see evidence_with_hud
HUD_ALWAYS = 0.95              # ... and for this much it is simply there
# The camera panel holds the head wherever it goes in the clip: percentiles of its boxes, and room for the hair and chin.
HEAD_REACH = (4, 96)
HEAD_ROOM = (0.3, 0.12)        # of the face's height, above and below
STRIP_MOST = 0.3               # of the camera's width or height: a strip of game beside it that is taken off
CAMERA_FACE_SIZE = (0.55, 1.8) # a face this much of the camera's usual one, inside it, says that the camera is there
CAPTION_BAND = 0.09
CAPTION_CANDIDATES = (0.78, 0.76, 0.80, 0.74, 0.82, 0.72, 0.84, 0.70)
# The renderer hangs the caption block from its row: one line sits just above it, a second line grows both ways.
# Cut-outs keep clear of this much above the row and this much below it (of the canvas height).
CAPTION_CLEAR = (CAPTION_BAND, CAPTION_BAND / 2)


def gaming_layout_mode() -> str:
    """``off`` (default) or ``auto``: the one place the switch is read."""
    value = os.getenv(GAMING_LAYOUT_ENV, "off").strip().lower()
    return value if value in GAMING_LAYOUT_MODES else "off"


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def x2(self) -> int:
        return self.x + self.w

    @property
    def y2(self) -> int:
        return self.y + self.h

    @property
    def area(self) -> int:
        return self.w * self.h

    def as_list(self) -> List[int]:
        return [self.x, self.y, self.w, self.h]


@dataclass
class FrameEvidence:
    """Per-pixel statistics over the sampled frames (proc resolution)."""
    persist: np.ndarray       # share of samples with an edge here
    persist_v: np.ndarray     # ... with a vertical line (horizontal gradient)
    persist_h: np.ndarray
    change: np.ndarray        # share of sample pairs in which the pixel changed
    edges: np.ndarray         # (N, h, w) bool, for per-sample checks
    times: List[float]
    centre_line: Optional[np.ndarray] = None  # (N,) share of the height a straight line down the middle covers
    average: Optional[np.ndarray] = None  # grey level, averaged over the samples

    @property
    def shape(self) -> Tuple[int, int]:
        return self.persist.shape


@dataclass
class GamingProfile:
    width: int
    height: int
    is_gaming: bool
    reason: str
    facecam: Optional[Rect] = None
    face: Optional[Box] = None
    hud: List[Rect] = field(default_factory=list)
    crosshair: bool = False
    moving_fraction: float = 0.0
    hud_edge_fraction: float = 0.0
    outside_face_rate: float = 0.0
    valid_fraction: float = 0.0
    fallback_ranges: List[Tuple[float, float]] = field(default_factory=list)
    check_masks: List[np.ndarray] = field(default_factory=list, repr=False)
    # A picture that stands still beside the camera: the part of it that carries detail (source pixels).
    focus: Optional[Rect] = None
    # ... and whether what changes in it sits in that part: then it fills the panel instead of being fitted whole.
    focus_fill: bool = False
    # A pictured face over the game (a channel logo, a drawn avatar), source pixels, and its cut-out mask:
    # (columns, rows, [(x, y, w, h) cells that belong to the picture]).
    sticker: Optional[Rect] = None
    sticker_mask: Optional[Tuple[int, int, List[Tuple[int, int, int, int]]]] = field(default=None, repr=False)
    # Seconds in which the screen is split down the middle (reason ``split_screen``): the halves are stacked.
    split_ranges: List[Tuple[float, float]] = field(default_factory=list)
    split_panes: List[Rect] = field(default_factory=list)
    virtual_camera: bool = False  # the camera has no rectangle (keyed-out streamer); one was drawn around the head
    # Where this layout applies (seconds). Empty: the whole clip.
    active: List[Tuple[float, float]] = field(default_factory=list)
    # A portrait picture between black bars (reason ``portrait_picture``), source pixels: shown whole.
    picture: Optional[Rect] = None
    # False for a call, a lesson or a program: it has the layout of a stream, but not its loud captions and close-ups.
    game: bool = True
    commented: bool = False          # a film, and somebody in this camera who talks about it
    # Gamma for a game played in the dark: on a phone in daylight its picture is black. And the grey levels (0 to 1) that
    # become black and white, or gamma alone would turn the dark into fog.
    lift: float = 1.0
    ground: Tuple[float, float] = (0.0, 1.0)
    # Everywhere the head goes in the camera (source pixels), and the seconds in which the camera is on screen but the
    # game's HUD is not (a menu, a cutscene): its cut-outs would paste patches of the menu. Not measured for Fleece.
    face_reach: Optional[Box] = None
    hud_gone: List[Tuple[float, float]] = field(default_factory=list)
    hud_masks: List[np.ndarray] = field(default_factory=list, repr=False)

    def shown_seconds(self, duration: float) -> float:
        total = sum(b - a for a, b in self.active) if self.active else duration
        return max(0.0, total - sum(b - a for a, b in self.fallback_ranges))

    def summary(self) -> Dict[str, Any]:
        return {
            "is_gaming": self.is_gaming, "reason": self.reason,
            "facecam": self.facecam.as_list() if self.facecam else None,
            "hud": [r.as_list() for r in self.hud], "crosshair": self.crosshair,
            "moving_fraction": round(self.moving_fraction, 3),
            "hud_edge_fraction": round(self.hud_edge_fraction, 4),
            "outside_face_rate": round(self.outside_face_rate, 3),
            "valid_fraction": round(self.valid_fraction, 3),
            "fallback_ranges": [[round(a, 3), round(b, 3)] for a, b in self.fallback_ranges],
            **({"hud_gone": [[round(a, 3), round(b, 3)] for a, b in self.hud_gone]} if self.hud_gone else {}),
            "virtual_camera": self.virtual_camera,
            "focus": self.focus.as_list() if self.focus else None,
            "focus_fill": self.focus_fill,
            "sticker": self.sticker.as_list() if self.sticker else None,
            "split_ranges": [[round(a, 3), round(b, 3)] for a, b in self.split_ranges],
            "active": [[round(a, 3), round(b, 3)] for a, b in self.active],
            **({"picture": self.picture.as_list()} if self.picture else {}),
            **({} if self.game else {"game": False}),
            **({"lift": self.lift, "ground": list(self.ground)} if self.lift > 1 else {}),
        }


# ---------------------------------------------------------------------------
# Sampling
# ---------------------------------------------------------------------------

def _slice_subranges(
    win_start: float,
    win_duration: float,
    *,
    clip_start: float = 0.0,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> Tuple[List[Tuple[float, float]], Optional[List[float]]]:
    """Map clip-time [win_start, win_start + win_duration] onto source ranges."""
    win_end = win_start + max(0.0, win_duration)
    if not (keep_ranges and len(keep_ranges) >= 2):
        return [(max(0.0, clip_start + win_start), max(0.0, clip_start + win_end))], None
    ranges: List[Tuple[float, float]] = []
    offsets: List[float] = []
    cursor = 0.0
    for idx, (src_a, src_b) in enumerate(keep_ranges):
        seg_len = max(0.0, src_b - src_a)
        out_a = float(output_offsets[idx]) if (output_offsets is not None and idx < len(output_offsets)) else cursor
        out_b = out_a + seg_len
        cursor = out_b
        lo, hi = max(win_start, out_a), min(win_end, out_b)
        if hi - lo > 1e-4:
            ranges.append((src_a + (lo - out_a), src_a + (hi - out_a)))
            offsets.append(lo - win_start)
    if not ranges:
        last_a, last_b = keep_ranges[-1]
        return [(last_a, min(last_b, last_a + max(0.05, win_duration)))], None
    return ranges, (offsets if output_offsets is not None else None)


def _window_decode_command(
    path: Path,
    vf: str,
    pix_fmt: str,
    *,
    win_start: Optional[float] = None,
    win_duration: Optional[float] = None,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> List[str]:
    """Build a bounded-thread ffmpeg rawvideo decode command for full or sliced inputs."""
    from .ffmpeg import build_analysis_range_args, resolve_ffmpeg_threads
    from .frame_pack import fast_decode_input_args

    threads = str(resolve_ffmpeg_threads())
    dur_hint = win_duration if win_duration is not None else clip_duration
    decode_args = fast_decode_input_args(duration_hint=dur_hint)

    if keep_ranges and len(keep_ranges) >= 2:
        if win_start is not None and win_duration is not None:
            sub_ranges, sub_offsets = _slice_subranges(
                win_start, win_duration, keep_ranges=keep_ranges, output_offsets=output_offsets
            )
            if len(sub_ranges) == 1:
                s0, s1 = sub_ranges[0]
                return [
                    "ffmpeg", "-v", "error", "-an", "-sn", *decode_args,
                    "-ss", f"{max(0.0, s0):.3f}", "-t", f"{max(0.01, s1 - s0):.3f}",
                    "-i", str(path), "-vf", vf,
                    "-pix_fmt", pix_fmt, "-f", "rawvideo", "-threads", threads, "-",
                ]
            in_args, flt_args = build_analysis_range_args(path, sub_ranges, vf, sub_offsets)
        else:
            in_args, flt_args = build_analysis_range_args(
                path,
                list(keep_ranges),
                vf,
                list(output_offsets) if output_offsets is not None else None,
            )
        return [
            "ffmpeg", "-v", "error", "-an", "-sn", *decode_args,
            *in_args, *flt_args,
            "-pix_fmt", pix_fmt, "-f", "rawvideo", "-threads", threads, "-",
        ]

    if win_start is not None and win_duration is not None:
        ss = max(0.0, clip_start + win_start)
        span = ["-ss", f"{ss:.3f}", "-t", f"{max(0.01, win_duration):.3f}"]
    elif clip_duration is not None:
        span = ["-ss", f"{max(0.0, clip_start):.3f}", "-t", f"{max(0.01, clip_duration):.3f}"]
    else:
        span = []
    return [
        "ffmpeg", "-v", "error", "-an", "-sn", *decode_args,
        *span, "-i", str(path), "-vf", vf,
        "-pix_fmt", pix_fmt, "-f", "rawvideo", "-threads", threads, "-",
    ]


def sample_clip_frames(
    path: Path,
    width: int,
    height: int,
    duration: float,
    *,
    start: Optional[float] = None,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> Tuple[List[float], np.ndarray]:
    """Evenly spaced BGR frames of the clip (or sliced window) at PROC_WIDTH, one sequential decode."""
    proc_w = round_to_even(min(PROC_WIDTH, width))
    proc_h = round_to_even(max(2, int(round(proc_w * height / width))))
    limit = MAX_SAMPLE_FPS if start is None else SEGMENT_MAX_SAMPLE_FPS
    fps = min(limit, MAX_SAMPLES / max(duration, 1e-3))
    cmd = _window_decode_command(
        path,
        f"fps={fps:.4f},scale={proc_w}:{proc_h}",
        "bgr24",
        win_start=start,
        win_duration=duration if start is not None else None,
        clip_start=clip_start,
        clip_duration=clip_duration,
        keep_ranges=keep_ranges,
        output_offsets=output_offsets,
    )
    result = subprocess.run(cmd, capture_output=True, timeout=300)
    if result.returncode != 0:
        raise RuntimeError("gaming analysis decode failed")
    frame_bytes = proc_w * proc_h * 3
    count = len(result.stdout) // frame_bytes
    frames = np.frombuffer(result.stdout[:count * frame_bytes], dtype=np.uint8).reshape(count, proc_h, proc_w, 3)
    return [i / fps for i in range(count)], frames


def detect_faces(frames: np.ndarray) -> List[List[Box]]:
    from .face_detection import open_yunet_detector

    total = len(frames)
    if total == 0:
        return []
    workers = min(4, max(1, (os.cpu_count() or 1) // 2))
    if total < 24 or workers <= 1:
        detector = open_yunet_detector()
        if detector is None:
            return [[] for _ in frames]
        try:
            return [[tuple(float(v) for v in box[:4]) for box in detector.detect(frame)] for frame in frames]
        finally:
            detector.close()

    def _run_chunk(chunk: np.ndarray) -> List[List[Box]]:
        detector = open_yunet_detector()
        if detector is None:
            return [[] for _ in chunk]
        try:
            return [[tuple(float(v) for v in box[:4]) for box in detector.detect(frame)] for frame in chunk]
        finally:
            detector.close()

    chunks = np.array_split(frames, workers)
    with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
        results = list(pool.map(_run_chunk, chunks))
    return [boxes for part in results for boxes in part]


_DEFAULT_DETECT_FACES = detect_faces


# ---------------------------------------------------------------------------
# A vertical picture inside a landscape file
# ---------------------------------------------------------------------------

def _without_ringing(level: np.ndarray, lo: int, hi: int) -> Tuple[int, int]:
    """[lo, hi) without the faint lines scaling rings into a bar: ``level`` is the mean brightness per column or row."""
    faint = BAR_RING_LEVEL * float(np.median(level[lo:hi]))
    for _ in range(BAR_RING_REACH):
        lo += int(hi - lo > 2 and level[lo] < faint)
        hi -= int(hi - lo > 2 and level[hi - 1] < faint)
    return lo, hi


def portrait_picture(frames: np.ndarray, width: int, height: int) -> Optional[Rect]:
    """The portrait picture a landscape file carries between black side bars (source pixels), or None.

    A bar column is black from top to bottom in nearly every sample that shows anything. Both sides carry one,
    each ends on the picture's edge, and what is left between them is clearly taller than wide. A strip of the
    same black above or below the picture goes with the bars. One sample pixel is taken off each cut edge: it
    mixes bar and picture.
    """
    if frames.ndim != 4 or len(frames) < MIN_SAMPLES or width <= height:
        return None
    # Nearly every clip has picture at its sides: a few samples say so before all of them are measured.
    side = max(1, int(frames.shape[2] * SIDE_BAR_MIN))
    look = frames[::max(1, len(frames) // 8)]
    # Only reject early if one column already exceeds the allowance for the
    # entire clip. A single flash in this small sample can otherwise veto it.
    for strip in (look[:, :, :side], look[:, :, -side:]):
        bright = strip.max(axis=(1, 3)) > BAR_BLACK_MAX
        if bright.sum(axis=0).max() > len(frames) * (1 - BAR_SUPPORT):
            return None
    grey = np.maximum(np.maximum(frames[..., 0], frames[..., 1]), frames[..., 2])
    lit = grey[np.count_nonzero(grey > BAR_BLACK_MAX, axis=(1, 2)) >= BAR_LIT_SHARE * grey[0].size]
    if len(lit) < MIN_SAMPLES:
        return None
    h, w = lit.shape[1:]
    bar_columns = (lit.max(axis=1) <= BAR_BLACK_MAX).mean(axis=0) >= BAR_SUPPORT
    inside = np.flatnonzero(~bar_columns)
    if not len(inside):
        return None
    x0, x1 = _without_ringing(lit.mean(axis=(0, 1)), int(inside[0]), int(inside[-1]) + 1)
    if x0 < SIDE_BAR_MIN * w or w - x1 < SIDE_BAR_MIN * w or x1 - x0 < PORTRAIT_PICTURE_MIN_WIDTH * w:
        return None
    bar_rows = (lit[:, :, x0:x1].max(axis=2) <= BAR_BLACK_MAX).mean(axis=0) >= BAR_SUPPORT
    rows = np.flatnonzero(~bar_rows)
    if not len(rows):
        return None
    y0, y1 = _without_ringing(lit[:, :, x0:x1].mean(axis=(0, 2)), int(rows[0]), int(rows[-1]) + 1)
    band = max(2, int(round(w * BAR_EDGE_COLUMNS)))
    lit_share = (lit[:, y0:y1, x0:x1] > BAR_BLACK_MAX).mean(axis=1)       # (samples, picture columns)
    for edge in (lit_share[:, :band], lit_share[:, :-band - 1:-1]):
        if float((edge.max(axis=1) >= BAR_EDGE_MIN_LIT).mean()) < BAR_EDGE_SUPPORT:
            return None
        if float(edge[:, :2].mean()) < BAR_EDGE_STRAIGHT * float(edge.mean()):
            return None
    # A strip too thin to be a bar is the picture's own dark edge and stays.
    y0 = y0 + 1 if y0 >= ROW_BAR_MIN * h else 0
    y1 = y1 - 1 if h - y1 >= ROW_BAR_MIN * h else h
    sx, sy = width / w, height / h
    left = clamp_even(int(np.ceil((x0 + 1) * sx)), 0, width - 2)
    right = clamp_even(int((x1 - 1) * sx), left + 2, width)
    top = clamp_even(int(np.ceil(y0 * sy)), 0, height - 2)
    bottom = clamp_even(int(y1 * sy), top + 2, height)
    picture = Rect(left, top, right - left, bottom - top)
    if picture.w > PORTRAIT_PICTURE_MAX_ASPECT * picture.h:
        return None
    return picture


def picture_profile(picture: Rect, seen: Optional[GamingProfile], width: int, height: int) -> GamingProfile:
    """The profile of a clip that is a portrait picture between bars. ``seen`` is what the whole frame was
    classified as: its camera, when it lies in the picture, says where the hook title goes and what
    source-caption masking must leave alone."""
    profile = GamingProfile(width=width, height=height, is_gaming=True, reason="portrait_picture", picture=picture)
    if seen is None:
        return profile
    profile.moving_fraction, profile.hud_edge_fraction = seen.moving_fraction, seen.hud_edge_fraction
    profile.outside_face_rate, profile.valid_fraction = seen.outside_face_rate, seen.valid_fraction
    profile.crosshair = seen.crosshair
    # Elements the game or the stream draws inside the picture: captions keep off them.
    profile.hud = [r for r in seen.hud
                   if r.x >= picture.x and r.x2 <= picture.x2 and r.y >= picture.y and r.y2 <= picture.y2]
    cam = seen.facecam
    if cam is None or seen.virtual_camera:
        return profile
    x0, y0 = max(cam.x, picture.x), max(cam.y, picture.y)
    x1, y1 = min(cam.x2, picture.x2), min(cam.y2, picture.y2)
    if x1 - x0 >= 2 and y1 - y0 >= 2:
        profile.facecam, profile.face = Rect(x0, y0, x1 - x0, y1 - y0), seen.face
    return profile


# ---------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------

def centre_line_score(vertical_lines: np.ndarray, gray: Optional[np.ndarray] = None) -> float:
    """How much of the height one straight vertical line near the middle of the screen covers.

    ``vertical_lines`` is (h, w) bool: a strong horizontal gradient. The best single column counts, so texture
    that merely has edges somewhere around the middle scores low. With ``gray`` the line must also be drawn:
    one flat colour from top to bottom beside that edge. A window mullion or a pole is shaded along its length
    and scores 0.
    """
    w = vertical_lines.shape[1]
    band = max(2, int(round(w * SPLIT_LINE_BAND)))
    lo = w // 2 - band
    columns = vertical_lines[:, lo:w // 2 + band + 1].mean(axis=0)
    best = int(np.argmax(columns))
    score = float(columns[best])
    if gray is not None and score > 0:
        # The divider's body is on one side of the edge or the other.
        spreads = []
        for x in (lo + best - 2, lo + best + 2):
            if 0 <= x < w:
                low, high = np.percentile(gray[:, x], (10, 90))
                spreads.append(float(high - low))
        if not spreads or min(spreads) > SPLIT_LINE_MAX_SPREAD:
            return 0.0
    return score


def measure_frames(frames: np.ndarray, times: Sequence[float]) -> FrameEvidence:
    """Edge persistence and change rate per pixel.

    A HUD edge is in the same place in most samples; an edge of the game world is
    somewhere else in the next one. The change rate says whether the picture
    around it moves at all (a slide deck or a locked-off camera does not).
    """
    count, h, w = frames.shape[:3]
    persist = np.zeros((h, w), np.float32)
    persist_v = np.zeros((h, w), np.float32)
    persist_h = np.zeros((h, w), np.float32)
    change = np.zeros((h, w), np.float32)
    average = np.zeros((h, w), np.float32)
    edges = np.zeros((count, h, w), bool)
    centre_line = np.zeros(count, np.float32)
    edge_sq = EDGE_MAGNITUDE * EDGE_MAGNITUDE
    previous = None
    for i, frame in enumerate(frames):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1)
        edges[i] = (gx * gx + gy * gy) > edge_sq
        persist += edges[i]
        lines_v = np.abs(gx) > LINE_MAGNITUDE
        persist_v += lines_v
        centre_line[i] = centre_line_score(lines_v, gray)
        persist_h += np.abs(gy) > LINE_MAGNITUDE
        if previous is not None:
            change += np.abs(gray - previous) > CHANGE_DIFF
        previous = gray
        average += gray
    n = max(1, count)
    return FrameEvidence(
        persist=persist / n, persist_v=persist_v / n, persist_h=persist_h / n,
        change=change / max(1, count - 1), edges=edges, times=list(times), centre_line=centre_line,
        average=average / n,
    )


# ---------------------------------------------------------------------------
# Facecam
# ---------------------------------------------------------------------------

@dataclass
class FaceTrack:
    """One head that sits in one place: its usual box, and the samples it was seen in."""
    box: Box
    samples: List[int]
    presence: float


def fixed_face_tracks(faces: Sequence[Sequence[Box]], w: int, h: int) -> List[FaceTrack]:
    """Every face that stays in one spot at one size, most seen first.

    A streamer's camera shows one head in one spot at one size, sample after sample. The game shows faces too
    (cutscenes, photoreal characters), often larger and right beside the camera, and a compilation shows a
    different camera in every segment. A spot is a detection that repeats almost exactly; every detection then joins
    the spot it fits best, so two cameras that sit close together in different segments stay two tracks.
    """
    if not faces:
        return []
    frame_area = float(w * h)
    usable = [
        [b for b in boxes if FACE_MIN_AREA <= b[2] * b[3] / frame_area <= FACE_MAX_AREA] for boxes in faces
    ]

    def offset(box: Box, ref: np.ndarray) -> Tuple[float, float, float]:
        return (abs(box[0] + box[2] / 2 - (ref[0] + ref[2] / 2)) / max(float(ref[2]), 1.0),
                abs(box[1] + box[3] / 2 - (ref[1] + ref[3] / 2)) / max(float(ref[3]), 1.0),
                box[3] / max(float(ref[3]), 1.0))

    # Seeds: detections that repeat almost exactly, followed through the samples in order.
    seeds: List[List[Box]] = []
    seen_at: List[List[int]] = []
    for i, boxes in enumerate(usable):
        taken: set = set()
        for box in boxes:
            best, best_d = None, None
            for k, members in enumerate(seeds):
                if k in taken:
                    continue
                dx, dy, ratio = offset(box, np.median(np.asarray(members[-9:], dtype=np.float32), axis=0))
                if dx <= 0.5 and dy <= 0.5 and 0.75 <= ratio <= 1.35 and (best_d is None or dx + dy < best_d):
                    best, best_d = k, dx + dy
            if best is None:
                seeds.append([box])
                seen_at.append([i])
                taken.add(len(seeds) - 1)
            else:
                seeds[best].append(box)
                seen_at[best].append(i)
                taken.add(best)
    # A head that leans forward for a while seeds a second spot: two spots that fit each other and were seen in
    # the same stretch of the clip are one camera.
    groups: List[Tuple[List[Box], int, int]] = []
    for members, at in sorted(zip(seeds, seen_at), key=lambda pair: -len(pair[0])):
        if len(members) < 2:
            continue
        ref = np.median(np.asarray(members, dtype=np.float32), axis=0)
        for g, (boxes_g, first, last) in enumerate(groups):
            dx, dy, ratio = offset(tuple(ref), np.median(np.asarray(boxes_g, dtype=np.float32), axis=0))
            if dx <= 0.9 and dy <= 0.9 and 0.55 <= ratio <= 1.8 and at[0] <= last and at[-1] >= first:
                groups[g] = (boxes_g + members, min(first, at[0]), max(last, at[-1]))
                break
        else:
            groups.append((list(members), at[0], at[-1]))
    spots = [np.median(np.asarray(m, dtype=np.float32), axis=0) for m, _, _ in groups if len(m) >= FACE_TRACK_MIN_SAMPLES]

    # Members: every detection goes to the spot it fits best; a lean or a turn still belongs to its camera.
    open_tracks: List[List[Tuple[int, Box]]] = [[] for _ in spots]
    for i, boxes in enumerate(usable):
        chosen: Dict[int, Tuple[float, Box]] = {}
        for box in boxes:
            best, best_d = None, None
            for k, spot in enumerate(spots):
                dx, dy, ratio = offset(box, spot)
                if dx <= 0.9 and dy <= 0.9 and 0.55 <= ratio <= 1.8:
                    d = dx + dy + abs(float(np.log(ratio)))
                    if best_d is None or d < best_d:
                        best, best_d = k, d
            if best is not None and (best not in chosen or best_d < chosen[best][0]):
                chosen[best] = (best_d, box)
        for k, (_, box) in chosen.items():
            open_tracks[k].append((i, box))

    tracks: List[FaceTrack] = []
    for members in open_tracks:
        if len(members) < FACE_TRACK_MIN_SAMPLES:
            continue
        arr = np.asarray([m[1] for m in members], dtype=np.float32)
        median = np.median(arr, axis=0)
        centres = arr[:, :2] + arr[:, 2:] / 2
        # A streamer leans and turns; a face that wanders further than its own size is not behind a fixed camera.
        if np.std(centres[:, 0]) > median[2] * 0.6 or np.std(centres[:, 1]) > median[3] * 0.6:
            continue
        tracks.append(FaceTrack(tuple(float(v) for v in median), [m[0] for m in members], len(members) / len(faces)))
    tracks.sort(key=lambda t: -len(t.samples))
    return tracks


def find_fixed_face(faces: Sequence[Sequence[Box]], w: int, h: int) -> Optional[Tuple[Box, float]]:
    """The face that sits in one place for most of the clip: (median box, presence)."""
    tracks = fixed_face_tracks(faces, w, h)
    if not tracks or tracks[0].presence < FACECAM_MIN_PRESENCE:
        return None
    return tracks[0].box, tracks[0].presence


def _line_candidates(
    profile: np.ndarray, lo: int, hi: int, edge: Optional[int], nearest_to: float, keep: int = 6,
    ends: bool = False,
) -> List[int]:
    """Positions in [lo, hi) where a persistent straight line crosses, nearest first, plus the frame edge."""
    lo, hi = max(0, lo), min(len(profile), hi)
    found = []
    i = lo
    while i < hi:
        if profile[i] >= 0.8:
            j = i
            while j + 1 < hi and profile[j + 1] >= 0.8:
                j += 1
            found.append((i + j) // 2)
            if ends and j - i >= 4:
                # A thick run is a border with something drawn against it (a sign, a shelf, a frame's ornament):
                # the border itself is at one of its ends.
                found.extend((i + 1, j - 1))
            i = j + 1
        else:
            i += 1
    if edge is not None:
        found.append(edge)
    return sorted(set(found), key=lambda p: abs(p - nearest_to))[:keep]


def quiet_lines(average: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Vertical and horizontal lines in the average of the samples: a step that stands out from the steps beside it.

    Averaging takes the noise away, so a border of a few grey levels is as sure as a drawn one."""
    lines = []
    for axis, kernel in ((1, (9, 1)), (0, (1, 9))):
        step = np.zeros_like(average)
        if axis == 1:
            step[:, 1:] = np.abs(np.diff(average, axis=1))
        else:
            step[1:] = np.abs(np.diff(average, axis=0))
        lines.append((step >= QUIET_LINE_STEP) & (step >= QUIET_LINE_STANDOUT * cv2.blur(step, kernel)))
    return lines[0], lines[1]


def find_quiet_facecam(evidence: FrameEvidence, face: Box) -> Optional[Rect]:
    """The dark camera over a dark game, whether the game stands still (a menu, a dialogue, a page) or moves.

    A dark room behind the streamer beside a dark game leaves no line that is strong in any one sample. In the average
    of the samples the border is there, because the streamer's room stays where it is.
    """
    if evidence.average is None:
        return None
    h, w = evidence.shape
    # A head that leans out of the camera's picture gets a box that reaches below it, so its upper part is looked at.
    x, y, fw, fh = face
    head = (x, max(0.0, y - 0.3 * fh), fw, 0.7 * fh)
    rect = find_facecam_rect(evidence, head, lines=quiet_lines(evidence.average))
    if rect is None:
        return None
    if min(rect.x, w - rect.x2) > QUIET_EDGE_REACH * w and min(rect.y, h - rect.y2) > QUIET_EDGE_REACH * h:
        return None
    band = max(4, int(rect.w * 0.08))
    sides = [
        evidence.change[max(0, rect.y - band):max(0, rect.y - 2), rect.x:rect.x2],
        evidence.change[rect.y2 + 2:rect.y2 + band, rect.x:rect.x2],
        evidence.change[rect.y:rect.y2, max(0, rect.x - band):max(0, rect.x - 2)],
        evidence.change[rect.y:rect.y2, rect.x2 + 2:rect.x2 + band],
    ]
    around = sorted(float(side.mean()) for side in sides if side.size)
    if len(around) < 2:
        return None
    # Nothing moves around it (chat scrolling above the camera is no reason to doubt it, so one side may move), or
    # everything around it does and the edge of the streamer's room does not.
    still = around[-2] <= QUIET_MAX_OUTSIDE_CHANGE
    edge = np.ones((rect.h, rect.w), bool)
    edge[band:-band, band:-band] = False
    calm = float(evidence.change[rect.y:rect.y2, rect.x:rect.x2][edge].mean())
    if not still and not (around[0] >= PATIENT_OUTSIDE_CHANGE and calm <= QUIET_EDGE_RATIO * around[0]):
        return None
    return rect


def find_facecam_rect(
    evidence: FrameEvidence, face: Box, patient: bool = False, lines: Optional[Tuple[np.ndarray, np.ndarray]] = None,
) -> Optional[Rect]:
    """The camera rectangle around a fixed face, in proc pixels.

    A camera inset has four straight borders that are there in every sample
    (a drawn frame, or just the camera picture meeting the game). Each side is
    looked for as a persistent line next to the face, or the frame edge itself,
    and the rectangle is accepted only when all four sides are lines for most of
    their length.

    ``patient`` is the second look when the first finds nothing: borders that show in fewer samples (a dark
    camera edge beside a dark cutscene) and a wider camera around a small head. The caller then asks for more
    proof that the rectangle is a camera.

    ``lines`` replaces the lines the evidence shows, see find_quiet_facecam.
    """
    h, w = evidence.shape
    fx, fy, fw, fh = face
    cx, cy = fx + fw / 2, fy + fh / 2
    # A border is a line that is drawn in most samples, or the place where the picture stops moving: the room
    # behind a streamer stands still while the game beside it changes all the time, whatever their colours.
    calm = cv2.blur(evidence.change, (3, 3))
    step_v = np.zeros((h, w), bool)
    step_h = np.zeros((h, w), bool)
    step_v[:, 2:-2] = np.abs(calm[:, 4:] - calm[:, :-4]) >= CHANGE_STEP
    step_h[2:-2, :] = np.abs(calm[4:, :] - calm[:-4, :]) >= CHANGE_STEP
    persistence = PATIENT_LINE_PERSISTENCE if patient else LINE_PERSISTENCE
    lines_v, lines_h = lines or ((evidence.persist_v >= persistence) | step_v, (evidence.persist_h >= persistence) | step_h)
    vertical = cv2.dilate(lines_v.astype(np.uint8), np.ones((1, 3), np.uint8))
    horizontal = cv2.dilate(lines_h.astype(np.uint8), np.ones((3, 1), np.uint8))

    y0, y1 = max(0, int(fy)), min(h, int(fy + fh) + 1)
    x0, x1 = max(0, int(fx)), min(w, int(fx + fw) + 1)
    if y1 - y0 < 4 or x1 - x0 < 4:
        return None
    col_profile = vertical[y0:y1].mean(axis=0)
    row_profile = horizontal[:, x0:x1].mean(axis=1)
    reach_x, reach_y = (fw * 8.0, fh * 6.0) if patient else (fw * 5.0, fh * 4.5)
    widest = fw * (PATIENT_MAX_FACE_WIDTHS if patient else 8)
    # A neon sign or a shelf behind the streamer draws lines too; the patient look keeps more of them.
    keep = 14 if patient else 6
    lefts = _line_candidates(col_profile, int(cx - reach_x), int(fx - fw * 0.1),
                             0 if cx - reach_x <= 0 else None, fx, keep, patient)
    rights = _line_candidates(col_profile, int(fx + fw * 1.1), int(cx + reach_x),
                              w - 1 if cx + reach_x >= w - 1 else None, fx + fw, keep, patient)
    tops = _line_candidates(row_profile, int(cy - reach_y), int(fy - fh * 0.1),
                            0 if cy - reach_y <= 0 else None, fy, keep, patient)
    bottoms = _line_candidates(row_profile, int(fy + fh * 1.1), int(cy + reach_y),
                               h - 1 if cy + reach_y >= h - 1 else None, fy + fh, keep, patient)

    def side(mask: np.ndarray, at: int, a: int, b: int, is_column: bool) -> float:
        limit = (w if is_column else h) - 1
        if at <= 0 or at >= limit:
            return 1.0  # the frame edge is a border
        line = mask[a:b, at] if is_column else mask[at, a:b]
        return float(line.mean()) if line.size else 0.0

    best: Optional[Tuple[Tuple[bool, float], Rect]] = None
    narrowest = max(fw * 1.5, FACECAM_MIN_WIDTH * w if fx_env.aim_enabled() else 0.0)
    for left in lefts:
        for right in rights:
            rw = right - left
            if not narrowest <= rw <= widest:
                continue
            for top in tops:
                for bottom in bottoms:
                    rh = bottom - top
                    if rh < fh * 1.4 or not 0.9 <= rw / max(1, rh) <= 2.5:
                        continue
                    if rw * rh > FACECAM_MAX_AREA * w * h:
                        continue
                    coverage = min(
                        side(vertical, left, top, bottom, True), side(vertical, right, top, bottom, True),
                        side(horizontal, top, left, right, False), side(horizontal, bottom, left, right, False),
                    )
                    if coverage < (QUIET_SIDE_COVERAGE if lines else FACECAM_SIDE_COVERAGE):
                        continue
                    # The largest rectangle with four clean sides: shelves and door frames behind the streamer
                    # close smaller ones, but rarely on all four sides for their whole length.
                    score = (coverage >= FACECAM_CLEAN_COVERAGE, rw * rh if coverage >= FACECAM_CLEAN_COVERAGE else coverage)
                    if best is None or score > best[0]:
                        best = (score, Rect(left, top, rw, rh))
    return best[1] if best else None


def without_game_strip(evidence: FrameEvidence, rect: Rect, face: Box) -> Rect:
    """The camera without the strip of game between it and the edge of the frame.

    The frame's edge counts as a border and the largest rectangle wins, so a camera a little way in from the edge was
    measured out to it. Where the picture moves all the time up to a line, and is calm behind it, that line is the border.
    """
    h, w = evidence.shape
    lines_v = cv2.dilate((evidence.persist_v >= LINE_PERSISTENCE).astype(np.uint8), np.ones((1, 3), np.uint8))
    lines_h = cv2.dilate((evidence.persist_h >= LINE_PERSISTENCE).astype(np.uint8), np.ones((3, 1), np.uint8))
    x0, y0, x1, y1 = rect.x, rect.y, rect.x2, rect.y2

    def border(drawn: np.ndarray, moving: np.ndarray, head: float) -> int:
        """How much to take off, for profiles that start at the frame's edge and a head that starts at ``head``."""
        for at in range(3, int(min(head, STRIP_MOST * len(drawn)))):
            if (drawn[at] >= FACECAM_CLEAN_COVERAGE and drawn[at + 1:at + 2].max(initial=0.0) <= drawn[at]
                    and float(moving[:at - 1].mean()) >= PATIENT_OUTSIDE_CHANGE
                    and float(moving[at + 2:at + 2 + max(4, at)].mean()) <= PATIENT_CALM_RATIO * float(moving[:at - 1].mean())):
                return at
        return 0

    rows, cols = slice(y0, y1), slice(x0, x1)
    across, change_x = lines_v[rows, cols].mean(axis=0), evidence.change[rows, cols].mean(axis=0)
    down, change_y = lines_h[rows, cols].mean(axis=1), evidence.change[rows, cols].mean(axis=1)
    fx, fy, fw, fh = face
    left = border(across, change_x, fx - x0) if x0 <= 0 else 0
    right = border(across[::-1], change_x[::-1], x1 - fx - fw) if x1 >= w - 1 else 0
    top = border(down, change_y, fy - y0) if y0 <= 0 else 0
    bottom = border(down[::-1], change_y[::-1], y1 - fy - fh) if y1 >= h - 1 else 0
    return Rect(x0 + left, y0 + top, rect.w - left - right, rect.h - top - bottom)


# ---------------------------------------------------------------------------
# HUD
# ---------------------------------------------------------------------------

def find_hud_regions(evidence: FrameEvidence, exclude: Optional[Rect] = None) -> Tuple[List[Rect], bool, np.ndarray]:
    """Boxes around persistent overlay elements (proc pixels), a crosshair flag, and the edge mask used."""
    h, w = evidence.shape
    mask = (evidence.persist >= HUD_PERSISTENCE).astype(np.uint8)
    if exclude is not None:
        pad = max(2, int(w * 0.006))
        mask[max(0, exclude.y - pad):exclude.y2 + pad + 1, max(0, exclude.x - pad):exclude.x2 + pad + 1] = 0
    size = max(3, int(round(w * HUD_MERGE_FRAC)) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (size, size))
    merged = cv2.morphologyEx(cv2.dilate(mask, kernel), cv2.MORPH_CLOSE, kernel)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(merged)
    grow = size // 2
    pad = max(1, int(round(w * HUD_PAD_FRAC)))
    regions: List[Rect] = []
    crosshair = False
    for index in range(1, count):
        x, y, bw, bh, _ = (int(v) for v in stats[index])
        pixels = int(mask[labels == index].sum())
        # Undo the dilation, then leave a little air around the element.
        x, y, bw, bh = x + grow, y + grow, bw - 2 * grow, bh - 2 * grow
        if bw <= 0 or bh <= 0 or pixels <= 0:
            continue
        x, y = max(0, x), max(0, y)
        bw, bh = min(bw, w - x), min(bh, h - y)
        if pixels < HUD_MIN_DENSITY * bw * bh:
            # A loose box (a few icons far apart) would paste a slab of the game world: keep its dense part.
            inside = (labels[y:y + bh, x:x + bw] == index) & (mask[y:y + bh, x:x + bw] > 0)
            cols, rows = inside.sum(axis=0), inside.sum(axis=1)
            keep_x = np.flatnonzero(cols >= cols.max() * 0.3)
            keep_y = np.flatnonzero(rows >= rows.max() * 0.3)
            x, bw = x + int(keep_x[0]), int(keep_x[-1] - keep_x[0]) + 1
            y, bh = y + int(keep_y[0]), int(keep_y[-1] - keep_y[0]) + 1
            pixels = int(mask[y:y + bh, x:x + bw].sum())
            if pixels < HUD_MIN_DENSITY * bw * bh:
                continue
        cx, cy = (x + bw / 2) / w, (y + bh / 2) / h
        if (abs(cx - 0.5) <= CROSSHAIR_RADIUS and abs(cy - 0.5) <= CROSSHAIR_RADIUS * w / h
                and bw <= CROSSHAIR_MAX_SIZE * w and bh <= CROSSHAIR_MAX_SIZE * w):
            crosshair = crosshair or pixels >= 4
            continue
        if pixels < HUD_MIN_EDGE_PIXELS:
            continue
        if bw * bh > HUD_MAX_AREA * w * h or bw > HUD_MAX_W * w or bh > HUD_MAX_H * h:
            continue
        if abs(cx - 0.5) < HUD_CENTER_BOX and abs(cy - 0.5) < HUD_CENTER_BOX:
            continue
        x0, y0 = max(0, x - pad), max(0, y - pad)
        regions.append(Rect(x0, y0, min(w, x + bw + pad) - x0, min(h, y + bh + pad) - y0))
    regions.sort(key=lambda r: (r.y, r.x))
    return regions, crosshair, mask


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def _rect_mask(shape: Tuple[int, int], rects: Sequence[Rect]) -> np.ndarray:
    mask = np.zeros(shape, bool)
    for r in rects:
        mask[max(0, r.y):r.y2, max(0, r.x):r.x2] = True
    return mask


def _facecam_border_mask(shape: Tuple[int, int], rect: Rect) -> np.ndarray:
    mask = np.zeros(shape, bool)
    h, w = shape
    for y in (rect.y, rect.y2):
        if 0 < y < h - 1:
            mask[y - 1:y + 2, rect.x:rect.x2] = True
    for x in (rect.x, rect.x2):
        if 0 < x < w - 1:
            mask[rect.y:rect.y2, x - 1:x + 2] = True
    return mask


def layout_check_masks(
    evidence: FrameEvidence, hud_mask: np.ndarray, facecam: Optional[Rect],
) -> List[np.ndarray]:
    """Pixel sets whose edges must be on screen while the detected stream layout is: the HUD, the camera border."""
    masks: List[np.ndarray] = []
    hud_pixels = hud_mask.astype(bool)
    if hud_pixels.sum() >= HUD_MIN_EDGE_PIXELS:
        masks.append(hud_pixels)
    if facecam is not None:
        border = _facecam_border_mask(evidence.shape, facecam) & (evidence.persist >= LINE_PERSISTENCE)
        if border.sum() >= 12:
            masks.append(border)
    return masks


def frame_layout_valid(frame_bgr: np.ndarray, masks: Sequence[np.ndarray]) -> bool:
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    edges = np.hypot(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1)) > EDGE_MAGNITUDE
    return all(edges[mask].mean() >= VALID_SAMPLE_SCORE for mask in masks)


def refine_fallback_ranges(
    path: Path,
    profile: "GamingProfile",
    duration: float,
    step: float,
    fixed: Sequence[float] = (),
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> List[Tuple[float, float]]:
    """Move each switch between the gaming layout and the full frame onto the frame where the stream changes.

    The samples are up to ``step`` apart; the seconds around a switch are decoded at full rate and checked frame
    by frame, so the camera panel never shows a few frames of something else.
    """
    masks = profile.check_masks
    if not masks or not profile.fallback_ranges:
        return profile.fallback_ranges
    h, w = masks[0].shape

    reach = min(step, REFINE_MAX_REACH)

    def switch(near: float, to_valid: bool) -> float:
        a = max(0.0, near - reach)
        cmd = _window_decode_command(
            path,
            f"fps={REFINE_FPS},scale={w}:{h}",
            "bgr24",
            win_start=a,
            win_duration=2 * reach,
            clip_start=clip_start,
            clip_duration=clip_duration,
            keep_ranges=keep_ranges,
            output_offsets=output_offsets,
        )
        result = subprocess.run(cmd, capture_output=True, timeout=120)
        size = w * h * 3
        count = len(result.stdout) // size if result.returncode == 0 else 0
        frames = np.frombuffer(result.stdout[:count * size], dtype=np.uint8).reshape(count, h, w, 3)
        states = [frame_layout_valid(frame, masks) for frame in frames]
        for i in range(1, len(states)):
            if states[i] == to_valid and states[i - 1] != to_valid:
                return a + (i - 0.5) / REFINE_FPS
        return near

    refined = []
    for start, end in profile.fallback_ranges:
        try:
            # An edge that is the start or end of this layout's own span is already exact.
            a = start if start <= 0.0 or any(abs(start - t) < 1e-3 for t in fixed) else switch(start, to_valid=False)
            b = end if end >= duration - 1e-3 or any(abs(end - t) < 1e-3 for t in fixed) else switch(end, to_valid=True)
        except Exception as exc:  # noqa: BLE001 - the sampled boundary still stands
            logger.debug("Gaming boundary refinement failed: %s", exc)
            a, b = start, end
        if b > a:
            refined.append((a, b))
    return refined


def refine_switches(path: Path, profile: "GamingProfile", duration: float, step: float, fixed: Sequence[float] = (),
                    **slice_kw: Any) -> None:
    """Both kinds of switch to the frame: the layout's own, and where the cut-outs of the HUD go and come back."""
    profile.fallback_ranges = refine_fallback_ranges(path, profile, duration, step, fixed, **slice_kw)
    if profile.hud_gone and profile.hud:
        profile.hud_gone = refine_fallback_ranges(
            path, replace(profile, fallback_ranges=profile.hud_gone, check_masks=profile.hud_masks), duration, step,
            fixed, **slice_kw)


def faint_samples_follow_clear_ones(scores: np.ndarray) -> np.ndarray:
    """Per sample: is the HUD on screen? ``scores`` is the share of its edges found in each sample.

    Clearly there at VALID_SAMPLE_SCORE, clearly gone below FAINT_SAMPLE_SCORE. In between it is faint (a HUD
    without a backing over a dark road) and counts as whatever the nearest clear sample says, the earlier one
    when two are equally near. A clip without one clear sample has no HUD on screen.
    """
    seen = scores >= VALID_SAMPLE_SCORE
    clear = np.flatnonzero(seen | (scores < FAINT_SAMPLE_SCORE))
    if not len(clear):
        return seen
    out = seen.copy()
    for i in np.flatnonzero(~seen & (scores >= FAINT_SAMPLE_SCORE)):
        nearest = clear[np.argmin(np.abs(clear - i))]        # argmin keeps the first, the earlier one
        out[i] = seen[nearest]
    return out


def layout_valid_samples(
    evidence: FrameEvidence, hud_mask: np.ndarray, facecam: Optional[Rect],
) -> np.ndarray:
    """Per sample: is the detected HUD (and camera border) actually on screen?

    Streams switch scenes (full-screen camera, a cutscene, a lobby). A sample in
    which under half of the persistent edges are present shows something else.
    """
    count = len(evidence.edges)
    valid = np.ones(count, bool)
    hud_pixels = hud_mask.astype(bool)
    for mask in layout_check_masks(evidence, hud_mask, facecam):
        scores = evidence.edges[:, mask].mean(axis=1)
        seen = scores >= VALID_SAMPLE_SCORE
        if mask.shape == hud_pixels.shape and np.array_equal(mask, hud_pixels):
            seen = faint_samples_follow_clear_ones(scores)
        valid &= seen
    if count >= 5:
        # One odd sample (a flash, a full-screen effect) is not a scene change.
        padded = np.pad(valid.astype(np.uint8), 2, mode="edge")
        valid = np.array([np.median(padded[i:i + 5]) for i in range(count)]) > 0
    return valid


def face_samples_inside(faces: Sequence[Sequence[Box]], camera: Rect, face: Box) -> List[List[Box]]:
    """Per sample: the faces in the camera's rectangle that have the size of the streamer's."""
    return [
        [box for box in boxes
         if camera.x <= box[0] + box[2] / 2 <= camera.x2 and camera.y <= box[1] + box[3] / 2 <= camera.y2
         and CAMERA_FACE_SIZE[0] <= box[3] / max(face[3], 1.0) <= CAMERA_FACE_SIZE[1]]
        for boxes in faces
    ]


def evidence_with_hud(evidence: FrameEvidence, facecam: Rect) -> FrameEvidence:
    """The evidence with its persistence taken over the samples that show the HUD.

    With a menu or a cutscene for a good part of the clip no element of the HUD reaches HUD_PERSISTENCE: only the
    lines it happens to share with the menu do, and slivers of it were cut out. Unchanged while the HUD stays."""
    drawn = evidence.persist >= HUD_SEED_PERSISTENCE
    drawn[max(0, facecam.y - CAMERA_FRAME):facecam.y2 + CAMERA_FRAME, max(0, facecam.x - CAMERA_FRAME):facecam.x2 + CAMERA_FRAME] = False
    if drawn.sum() < HUD_MIN_EDGE_PIXELS:
        return evidence
    shown = evidence.edges[:, drawn].mean(axis=1) >= VALID_SAMPLE_SCORE
    if not HUD_SEED_PERSISTENCE <= shown.mean() <= HUD_ALWAYS or shown.sum() < FACE_TRACK_MIN_SAMPLES:
        return evidence
    return replace(evidence, persist=evidence.edges[shown].mean(axis=0, dtype=np.float32))


def camera_samples(
    evidence: FrameEvidence, hud_mask: np.ndarray, facecam: Rect, seen: Sequence[Sequence[Box]], framed: bool,
) -> Tuple[np.ndarray, np.ndarray]:
    """Per sample: is the camera on screen, and is the HUD?

    The two come and go on their own: a menu or a cutscene takes the HUD away while the streamer stays where they
    are. The camera is there while its border is, or a face of the streamer's size is in it (beside a dark menu the
    border fades). A circular camera has no straight border: only the face establishes its presence.
    """
    hud_there = layout_valid_samples(evidence, hud_mask, None)
    border = layout_check_masks(evidence, np.zeros_like(hud_mask), facecam) if framed else []
    there = evidence.edges[:, border[0]].mean(axis=1) >= VALID_SAMPLE_SCORE if border else hud_there.copy()
    if not framed:
        there = np.zeros_like(hud_there, dtype=bool)
    if len(seen) == len(there):
        there |= np.array([bool(boxes) for boxes in seen], bool)
    if len(there) >= 5:
        padded = np.pad(there.astype(np.uint8), 2, mode="edge")
        there = np.array([np.median(padded[i:i + 5]) for i in range(len(there))]) > 0
    return there, hud_there


def fallback_ranges(valid: np.ndarray, times: Sequence[float], duration: float) -> List[Tuple[float, float]]:
    """Spans (seconds) in which the gaming layout does not apply; short blips are ignored."""
    ranges: List[Tuple[float, float]] = []
    step = (times[1] - times[0]) if len(times) > 1 else duration
    start: Optional[int] = None
    for i, ok in enumerate(list(valid) + [True]):
        if not ok and start is None:
            start = i
        elif ok and start is not None:
            a = 0.0 if start == 0 else times[start] - step / 2
            b = duration if i >= len(valid) else times[i] - step / 2
            if b - a >= MIN_FALLBACK_SECONDS:
                ranges.append((max(0.0, a), min(duration, b)))
            start = None
    return ranges


def split_screen_ranges(evidence: FrameEvidence, duration: float) -> List[Tuple[float, float]]:
    """Spans (seconds) in which a divider splits the screen into a left and a right picture."""
    if evidence.centre_line is None:
        return []
    present = evidence.centre_line >= SPLIT_LINE_COVERAGE
    count = len(present)
    if count >= 3:
        # One sample is not a split (a lamp post in the middle of the road) and not the end of one (a flash).
        padded = np.pad(present.astype(np.uint8), 1, mode="edge")
        present = np.array([np.median(padded[i:i + 3]) for i in range(count)]) > 0
    times = evidence.times
    step = (times[1] - times[0]) if count > 1 else duration
    ranges: List[Tuple[float, float]] = []
    start: Optional[int] = None
    for i, on in enumerate(list(present) + [False]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            a = 0.0 if start == 0 else times[start] - step / 2
            b = duration if i >= count else times[i] - step / 2
            if b - a >= SPLIT_MIN_SECONDS:
                ranges.append((max(0.0, a), min(duration, b)))
            start = None
    return ranges


def refine_split_ranges(
    path: Path,
    ranges: Sequence[Tuple[float, float]],
    duration: float,
    step: float,
    shape: Tuple[int, int],
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> List[Tuple[float, float]]:
    """Move each start and end of a split onto the frame where the divider appears or goes."""
    h, w = shape

    reach = min(step, REFINE_MAX_REACH)

    def switch(near: float, appears: bool) -> float:
        a = max(0.0, near - reach)
        cmd = _window_decode_command(
            path,
            f"fps={REFINE_FPS},scale={w}:{h}",
            "gray",
            win_start=a,
            win_duration=2 * reach,
            clip_start=clip_start,
            clip_duration=clip_duration,
            keep_ranges=keep_ranges,
            output_offsets=output_offsets,
        )
        result = subprocess.run(cmd, capture_output=True, timeout=120)
        count = len(result.stdout) // (w * h) if result.returncode == 0 else 0
        if count < 2:
            return near
        gray = np.frombuffer(result.stdout[:count * w * h], dtype=np.uint8).reshape(count, h, w)
        states = [
            centre_line_score(np.abs(cv2.Sobel(f.astype(np.float32), cv2.CV_32F, 1, 0)) > LINE_MAGNITUDE, f)
            >= SPLIT_LINE_COVERAGE
            for f in gray
        ]
        for i in range(1, count):
            if states[i] == appears and states[i - 1] != appears:
                return a + (i - 0.5) / REFINE_FPS
        return near

    refined = []
    for start, end in ranges:
        try:
            a = start if start <= 0.0 else switch(start, True)
            b = end if end >= duration - 1e-3 else switch(end, False)
        except Exception as exc:  # noqa: BLE001 - the sampled boundary still stands
            logger.debug("Split boundary refinement failed: %s", exc)
            a, b = start, end
        if b > a:
            refined.append((a, b))
    return refined


def fallback_ranges_within(
    valid: np.ndarray, times: Sequence[float], spans: Sequence[Tuple[float, float]],
) -> List[Tuple[float, float]]:
    """``fallback_ranges`` for a layout that applies in ``spans`` only; the samples are those inside the spans."""
    ranges: List[Tuple[float, float]] = []
    for lo, hi in spans:
        inside = [i for i, t in enumerate(times) if lo - 1e-6 <= t < hi]
        if not inside:
            continue
        step = (times[inside[1]] - times[inside[0]]) if len(inside) > 1 else hi - lo
        start: Optional[int] = None
        for n, i in enumerate(inside + [None]):
            ok = True if i is None else bool(valid[i])
            if not ok and start is None:
                start = n
            elif ok and start is not None:
                a = lo if start == 0 else times[inside[start]] - step / 2
                b = hi if i is None else times[i] - step / 2
                if b - a >= MIN_FALLBACK_SECONDS:
                    ranges.append((max(lo, a), min(hi, b)))
                start = None
    return ranges


def still_focus(evidence: FrameEvidence, facecam: Rect) -> Tuple[Rect, bool]:
    """The part of a still picture that carries detail (proc pixels): a phone held up in the game, a menu.

    Edges that are there in most samples, outside the camera; the box that holds nearly all of them, with a
    little air. A picture with detail everywhere (slides, a map) gives the whole frame. The second value says
    that what changes in the picture sits in the returned part: it may then fill the panel.
    """
    h, w = evidence.shape
    detail = evidence.persist >= STILL_DETAIL_PERSISTENCE
    detail[max(0, facecam.y - 4):facecam.y2 + 4, max(0, facecam.x - 4):facecam.x2 + 4] = False
    if detail.sum() < HUD_MIN_EDGE_PIXELS:
        return Rect(0, 0, w, h), False

    def span(profile: np.ndarray, size: int) -> Tuple[int, int]:
        total = np.cumsum(profile.astype(np.float64))
        lo = int(np.searchsorted(total, total[-1] * STILL_FOCUS_QUANTILES[0]))
        hi = int(np.searchsorted(total, total[-1] * STILL_FOCUS_QUANTILES[1]))
        pad = int(round(size * STILL_FOCUS_PAD))
        return max(0, lo - pad), min(size, hi + 1 + pad)

    x0, x1 = span(detail.sum(axis=0), w)
    y0, y1 = span(detail.sum(axis=1), h)
    # In a still picture every edge persists, grass as much as text, so detail alone often spans the frame.
    # What changes in it says where to look: a message scrolling on a phone, a cursor in a menu. When all of
    # that sits in one part of the width, that part is the picture's subject and fills the panel. Changes
    # across the width (chat on one side, a counter on the other) leave the picture whole.
    # Two changes at least, whatever the number of samples: one pop-up in a short clip is not activity.
    pairs = max(1, len(evidence.edges) - 1)
    active = evidence.change >= max(STILL_ACTIVITY_RATE, 2.0 / pairs)
    # The camera, its frame and the alerts stacked on it are not part of the picture.
    reach = int(CAM_DECORATION_REACH * w)
    active[max(0, facecam.y - reach):facecam.y2 + reach, max(0, facecam.x - reach):facecam.x2 + reach] = False
    active[:, :x0] = False
    active[:, x1:] = False
    if active.sum() >= STILL_ACTIVITY_MIN_AREA * w * h:
        # The window the panel can show at full height (a little under the frame's height wide) that holds the
        # most of it. One subject is nearly all inside; two at opposite sides are not.
        window = min(x1 - x0, max(2, int(round((y1 - y0) * STILL_WINDOW_ASPECT))))
        columns = np.concatenate(([0.0], np.cumsum(active.sum(axis=0).astype(np.float64))))
        inside = columns[x0 + window:x1 + 1] - columns[x0:x1 + 1 - window]
        if len(inside) and inside.max() >= STILL_SUBJECT_SHARE * columns[-1] and window < x1 - x0:
            best = np.flatnonzero(inside >= inside.max() - 1e-9)
            left = x0 + int(best[len(best) // 2])
            # The subject is sharp: that part holds its share of the picture's lines. A blurred backdrop
            # shimmering behind a menu changes too, and the menu's text is elsewhere.
            lines = detail[:, x0:x1].sum(axis=0).astype(np.float64)
            share = lines[left - x0:left - x0 + window].sum() / max(1.0, lines.sum())
            if share >= STILL_SUBJECT_DETAIL * window / (x1 - x0):
                return Rect(left, y0, window, max(2, y1 - y0)), True
    return Rect(x0, y0, max(2, x1 - x0), max(2, y1 - y0)), False


def still_scene(evidence: FrameEvidence, facecam: Rect) -> bool:
    """Whether a still picture is a place rather than a page: light falls on it, so hardly any of it is one flat colour."""
    if evidence.average is None:
        return False
    across, down = np.zeros_like(evidence.average), np.zeros_like(evidence.average)
    across[:, 1:] = np.abs(np.diff(evidence.average, axis=1))
    down[1:] = np.abs(np.diff(evidence.average, axis=0))
    lit = evidence.average > STILL_LIT
    lit[facecam.y:facecam.y2, facecam.x:facecam.x2] = False
    if lit.mean() < 0.05:
        return False
    return float((cv2.blur(np.maximum(across, down), (7, 7))[lit] < STILL_FLAT_STEP).mean()) < STILL_PAGE_FLAT_SHARE


def scene_focus(evidence: FrameEvidence, facecam: Rect, aspect: float) -> Rect:
    """The middle of a still scene in the shape of its panel, off the camera, without half a line of subtitles."""
    h, w = evidence.shape
    crop = gameplay_crop(w, h, max(2, int(round(CANVAS_W / aspect))), facecam)
    zone = int(h * STILL_TEXT_ZONE)
    # A line of text comes and goes a few times at most, and nothing else changes there.
    active = evidence.change[zone:, crop.x:crop.x2] >= 0.5 / max(1, len(evidence.edges) - 1)
    rows = np.flatnonzero(active.mean(axis=1) >= 0.02)
    if not len(rows):
        return crop
    height = max(zone, zone + int(rows[0]) - int(0.02 * h))
    width = min(crop.w, int(round(height * aspect)))
    return Rect(crop.x + (crop.w - width) // 2, 0, width, height)


def sticker_region(
    evidence: FrameEvidence, face: Box
) -> Optional[Tuple[Rect, Tuple[int, int, List[Tuple[int, int, int, int]]]]]:
    """The drawn picture a still face belongs to (proc pixels) and its cut-out mask, or None.

    A logo or an avatar is drawn over the game: its pixels never change and it has lines of its own. Flat sky
    behind it does not change either but has no lines, and the game around it moves. The picture is the patch
    of unchanging pixels near persistent edges that holds the face.
    """
    h, w = evidence.shape
    fx, fy, fw, fh = face
    side, up, down = STICKER_REACH
    wx0, wx1 = max(0, int(fx - side * fw)), min(w, int(fx + (1 + side) * fw))
    wy0, wy1 = max(0, int(fy - up * fh)), min(h, int(fy + (1 + down) * fh))
    if wx1 - wx0 < 8 or wy1 - wy0 < 8:
        return None
    still = evidence.change[wy0:wy1, wx0:wx1] < FACE_PIXEL_CHANGE_RATE
    lines = (evidence.persist[wy0:wy1, wx0:wx1] >= HUD_PERSISTENCE).astype(np.uint8)
    reach = max(3, int(round(fw * 0.35))) | 1
    near_lines = cv2.dilate(lines, np.ones((reach, reach), np.uint8)) > 0
    drawn = (still & near_lines).astype(np.uint8)
    drawn = cv2.morphologyEx(drawn, cv2.MORPH_CLOSE, np.ones((reach, reach), np.uint8))
    count, labels = cv2.connectedComponents(drawn, connectivity=8)
    cy, cx = int(fy + fh / 2) - wy0, int(fx + fw / 2) - wx0
    if count < 2 or not (0 <= cy < labels.shape[0] and 0 <= cx < labels.shape[1]) or labels[cy, cx] == 0:
        return None
    body = labels == labels[cy, cx]
    ys, xs = np.nonzero(body)
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    # A patch that runs out of the window on several sides is the scene (a still background), not a picture.
    # A patch that runs out of the window is more than a picture around a face: a HUD panel beside it, a bar
    # across the screen, a wordmark, or the scene itself standing still. Cut off there it would be half a logo.
    touching = sum((x0 == 0 and wx0 > 0, y0 == 0 and wy0 > 0, x1 == body.shape[1] and wx1 < w, y1 == body.shape[0] and wy1 < h))
    if touching or (x1 - x0) < fw or (y1 - y0) < fh:
        return None
    if (x1 - x0) * (y1 - y0) > STICKER_MAX_FACE_AREAS * fw * fh:
        return None
    body = body[y0:y1, x0:x1]
    scale = STICKER_GRID / max(body.shape)
    cols, rows = max(2, int(round(body.shape[1] * scale))), max(2, int(round(body.shape[0] * scale)))
    grid = cv2.resize(body.astype(np.uint8) * 255, (cols, rows), interpolation=cv2.INTER_AREA) >= 110
    # Runs along each row, with equal runs in consecutive rows joined into one taller cell.
    cells: List[Tuple[int, int, int, int]] = []
    open_runs: Dict[Tuple[int, int], int] = {}
    for row in range(rows + 1):
        runs: List[Tuple[int, int]] = []
        if row < rows:
            padded = np.concatenate(([False], grid[row], [False]))
            edges = np.flatnonzero(padded[1:] != padded[:-1])
            runs = [(int(a), int(b - a)) for a, b in zip(edges[::2], edges[1::2])]
        for run in [r for r in open_runs if r not in runs]:
            cells.append((run[0], open_runs[run], run[1], row - open_runs.pop(run)))
        for run in runs:
            open_runs.setdefault(run, row)
    if not cells or len(cells) > STICKER_MAX_BOXES:
        return None
    return Rect(wx0 + x0, wy0 + y0, x1 - x0, y1 - y0), (cols, rows, cells)


ROUND_CAMERA_LINE_PERSISTENCE = 0.35  # a dark camera edge beside a dark scene draws no line in many samples
ROUND_CAMERA_MIN_RING = 0.55    # share of the circle that is such a line ...
ROUND_CAMERA_MIN_ARC = 0.4      # ... with at least this share in ROUND_CAMERA_MIN_ARCS of its four quarters
ROUND_CAMERA_MIN_ARCS = 3
ROUND_CAMERA_MIN_INSIDE = 0.75  # share of the circle that has to lie inside the picture
ROUND_CAMERA_RADII = (0.9, 4.0)  # in face heights
ROUND_CAMERA_AROUND_STEPS = (-10, -8, -6, -5, 5, 6, 8, 10)  # proc pixels smaller and larger than the circle
ROUND_CAMERA_MAX_BESIDE = 0.4    # share of those circles that may be lines (measured: camera 0.11-0.15, clutter 0.54-0.79)
ROUND_CAMERA_MIN_STANDOUT = 0.3  # the circle's own share above theirs
ROUND_CAMERA_FINE_LOOKS = 6     # rough finds looked at closely
ROUND_CAMERA_MIN_RADIUS = 0.03  # of the picture's width: smaller rings are icons and buttons
ROUND_CAMERA_PANEL_ASPECT = CANVAS_W / FACECAM_PANEL_MAX
ROUND_CAMERA_PANEL_REACH = 1.06  # the panel's rectangle against the largest one inside the circle


def find_round_camera(evidence: FrameEvidence, face: Box) -> Optional[Tuple[float, float, float]]:
    """A camera shown in a circle around a fixed face: (centre x, centre y, radius) in proc pixels.

    The circle's edge is a line in most samples, round most of the way, and the face sits inside it. Where the
    camera's dark room meets a dark scene there is no line to see, so a part of the circle may be missing, but
    not a whole side of it.
    """
    h, w = evidence.shape
    fx, fy, fw, fh = face
    fcx, fcy = fx + fw / 2, fy + fh / 2
    r_min = max(int(ROUND_CAMERA_MIN_RADIUS * w), int(ROUND_CAMERA_RADII[0] * fh))
    r_max = int(ROUND_CAMERA_RADII[1] * fh) + 1
    if r_max < r_min:
        return None
    pad = r_max + 4
    line = cv2.dilate((evidence.persist >= ROUND_CAMERA_LINE_PERSISTENCE).astype(np.uint8), np.ones((3, 3), np.uint8))
    lines = np.pad(line.astype(bool), pad)
    frame = np.pad(np.ones((h, w), bool), pad)
    corners = [(fx, fy), (fx + fw, fy), (fx, fy + fh), (fx + fw, fy + fh)]

    def look(xs: np.ndarray, ys: np.ndarray, radii: Sequence[int], points: int,
             floor: Optional[float] = None) -> List[Tuple[float, float, float, float]]:
        """The best circle for each of these radii, among these centres: (score, x, y, radius).

        ``floor`` replaces every test with a bare minimum score: how much of any circle here is a line.
        """
        gy, gx = np.meshgrid(ys, xs, indexing="ij")
        farthest = np.max([np.hypot(gx - px, gy - py) for px, py in corners], axis=0)
        angles = np.linspace(0.0, 2 * np.pi, points, endpoint=False)
        quarter = (np.arange(points) * 4) // points
        found: List[Tuple[float, float, float, float]] = []
        for radius in radii:
            ox = np.rint(radius * np.cos(angles)).astype(np.int64)
            oy = np.rint(radius * np.sin(angles)).astype(np.int64)
            py_, px_ = gy[..., None] + oy + pad, gx[..., None] + ox + pad
            on, seen = lines[py_, px_], frame[py_, px_]
            inside = seen.sum(axis=-1)
            score = (on & seen).sum(axis=-1) / np.maximum(inside, 1)
            arcs = np.zeros(gy.shape, np.int64)
            for q in range(4):
                part = quarter == q
                shown = seen[..., part].sum(axis=-1)
                arcs += ((shown >= 0.5 * part.sum())
                         & (on[..., part].sum(axis=-1) >= ROUND_CAMERA_MIN_ARC * np.maximum(shown, 1)))
            ok = ((farthest <= radius * 0.98) & (inside >= ROUND_CAMERA_MIN_INSIDE * points)
                  & (arcs >= ROUND_CAMERA_MIN_ARCS) & (score >= ROUND_CAMERA_MIN_RING))
            if floor is not None:
                ok = score >= floor
            if not ok.any():
                continue
            masked = np.where(ok, score, -1.0)
            iy, ix = np.unravel_index(int(np.argmax(masked)), masked.shape)
            found.append((float(masked[iy, ix]), float(gx[iy, ix]), float(gy[iy, ix]), float(radius)))
        return found

    # Centres to try: around the face, a little below it (head room is above, shoulders below). A coarse look
    # first, with a line map thick enough not to miss the circle between two steps, then a fine one around it.
    xs = np.arange(max(0, int(fcx - 0.7 * fw)), min(w, int(fcx + 0.7 * fw) + 1), 2)
    ys = np.arange(max(0, int(fcy - 0.4 * fh)), min(h, int(fcy + 1.6 * fh) + 1), 2)
    if not len(xs) or not len(ys):
        return None
    fine_lines = lines
    lines = np.pad(cv2.dilate(line, np.ones((5, 5), np.uint8)).astype(bool), pad)
    rough = sorted(look(xs, ys, range(r_min, r_max + 1, 2), 64), reverse=True)[:ROUND_CAMERA_FINE_LOOKS]
    lines = fine_lines
    best: Optional[Tuple[float, float, float, float]] = None
    for _, cx, cy, radius in rough:
        fine = look(np.arange(max(0, int(cx) - 2), min(w, int(cx) + 3)),
                    np.arange(max(0, int(cy) - 2), min(h, int(cy) + 3)),
                    range(max(r_min, int(radius) - 2), int(radius) + 3), 128)
        for score, fx_, fy_, fr in sorted(fine, reverse=True)[:1]:
            # A drawn circle stands alone: a little smaller or larger there is no ring. A busy picture (shelves,
            # a patterned wall) puts lines on every circle around the face.
            around = []
            for step in ROUND_CAMERA_AROUND_STEPS:
                if fr + step >= 4:
                    around += [c[0] for c in look(np.array([int(fx_)]), np.array([int(fy_)]), [int(fr + step)], 128, floor=0.0)]
            beside = float(np.median(around)) if around else 0.0
            if beside > ROUND_CAMERA_MAX_BESIDE or score - beside < ROUND_CAMERA_MIN_STANDOUT:
                continue
            if best is None or score > best[0]:
                best = (score, fx_, fy_, fr)
    return best[1:] if best else None


def round_camera_rect(circle: Tuple[float, float, float], w: int, h: int) -> Rect:
    """The part of a round camera the top panel shows: the widest panel-shaped rectangle inside the circle."""
    cx, cy, radius = circle
    half_w = radius * ROUND_CAMERA_PANEL_ASPECT / float(np.hypot(1.0, ROUND_CAMERA_PANEL_ASPECT)) * ROUND_CAMERA_PANEL_REACH
    half_h = half_w / ROUND_CAMERA_PANEL_ASPECT
    x0, y0 = int(max(0.0, cx - half_w)), int(max(0.0, cy - half_h))
    x1, y1 = int(min(float(w), cx + half_w)), int(min(float(h), cy + half_h))
    return Rect(x0, y0, max(2, x1 - x0), max(2, y1 - y0))


def virtual_camera_rect(face: Box, w: int, h: int) -> Rect:
    """A camera rectangle for a streamer shown without one (background keyed out): head and shoulders."""
    fx, fy, fw, fh = face
    cw = min(float(w), fw * VIRTUAL_CAMERA_WIDTH)
    x0 = int(min(max(0.0, fx + fw / 2 - cw / 2), w - cw))
    y0 = int(max(0.0, fy - fh * VIRTUAL_CAMERA_ABOVE))
    y1 = int(min(float(h), fy + fh * (1 + VIRTUAL_CAMERA_BELOW)))
    return Rect(x0, y0, int(cw), max(2, y1 - y0))


def side_by_side(a: Box, b: Box) -> bool:
    """Two heads sitting next to each other: one row, like sizes, close together."""
    taller, wider = max(a[3], b[3]), max(a[2], b[2])
    if min(a[3], b[3]) <= 0 or taller > KEYED_GROUP_SIZE * min(a[3], b[3]):
        return False
    if abs((a[1] + a[3] / 2) - (b[1] + b[3] / 2)) > KEYED_GROUP_ROW * taller:
        return False
    gap = max(a[0], b[0]) - min(a[0] + a[2], b[0] + b[2])
    return gap <= KEYED_GROUP_GAP * wider


def keyed_group(lead: Box, others: Sequence[Box]) -> List[Box]:
    """The lead head and every head that sits beside it, or beside one that does."""
    group, rest = [lead], [b for b in others if b != lead]
    grown = True
    while grown:
        grown = False
        for box in list(rest):
            if any(side_by_side(box, member) for member in group):
                group.append(box)
                rest.remove(box)
                grown = True
    return group


def group_camera_rect(heads: Sequence[Box], w: int, h: int) -> Tuple[Rect, Box]:
    """One camera rectangle around heads that sit side by side, and the box that holds the heads."""
    rects = [virtual_camera_rect(box, w, h) for box in heads]
    x0, y0 = min(r.x for r in rects), min(r.y for r in rects)
    x1, y1 = max(r.x2 for r in rects), max(r.y2 for r in rects)
    fx0, fy0 = min(b[0] for b in heads), min(b[1] for b in heads)
    fx1, fy1 = max(b[0] + b[2] for b in heads), max(b[1] + b[3] for b in heads)
    return Rect(x0, y0, max(2, x1 - x0), max(2, y1 - y0)), (fx0, fy0, fx1 - fx0, fy1 - fy0)


def is_alive(evidence: FrameEvidence, box: Box) -> bool:
    """A head moves and talks, so its own pixels change. A face in a channel logo or a drawn avatar never does,
    however much the game moves behind it."""
    x, y, bw, bh = box
    patch = evidence.change[int(y + bh * 0.15):int(y + bh * 0.85) + 1, int(x + bw * 0.15):int(x + bw * 0.85) + 1]
    if not patch.size or len(evidence.edges) < FACE_MOTION_MIN_SAMPLES:
        return True
    return float((patch >= FACE_PIXEL_CHANGE_RATE).mean()) >= MIN_FACE_MOTION


def classify_gaming(
    evidence: FrameEvidence,
    faces: Sequence[Sequence[Box]],
    width: int,
    height: int,
    duration: float,
    track: Optional[FaceTrack] = None,
    spans: Optional[Sequence[Tuple[float, float]]] = None,
) -> GamingProfile:
    """Decide whether the sampled clip is gameplay, and where its parts are (source pixels).

    ``track`` names the camera's face when the caller already knows it (one camera of several in a clip);
    ``spans`` are then the seconds the samples come from.
    """
    h, w = evidence.shape
    sx, sy = width / w, height / h

    facecam: Optional[Rect] = None
    face_box: Optional[Box] = None
    virtual = False
    tracks = [track] if track is not None else fixed_face_tracks(faces, w, h)
    candidates = [t for t in tracks if track is not None or t.presence >= FACECAM_MIN_PRESENCE]
    # A streamer in a cap who looks down at the controller is detected in a few samples only. The rectangle
    # around that head still counts when its border is on screen for the whole clip.
    seldom = [t for t in tracks if t not in candidates and t.presence >= FACECAM_SELDOM_PRESENCE]
    def always_there(rect: Rect, persistence: float) -> bool:
        border = _facecam_border_mask((h, w), rect) & (evidence.persist >= persistence)
        if border.sum() < 12:
            return False
        return float((evidence.edges[:, border].mean(axis=1) >= VALID_SAMPLE_SCORE).mean()) >= FACECAM_SELDOM_BORDER

    def alive(box: Box) -> bool:
        return is_alive(evidence, box)

    def keyed_streamer(box: Box) -> bool:
        # A streamer without a camera rectangle sits small, or at the edge of the picture, beside the game.
        # A person in the middle of the frame at a size that fills it is being filmed (a vlog).
        largest = VIRTUAL_CAMERA_FACE_MAX_AREA
        if box[1] + box[3] >= KEYED_LOW_CHIN * h and len(regions) >= HOST_HUD_REGIONS:
            largest = KEYED_LOW_FACE_MAX_AREA
        if box[2] * box[3] > largest * w * h or not alive(box):
            return False
        if box[2] * box[3] <= KEYED_FREE_FACE_AREA * w * h:
            return True
        r = virtual_camera_rect(box, w, h)
        # At the sides the head-and-shoulders rectangle touches the edge. At the top the head itself nearly
        # does (someone filmed has headroom); at the bottom the body runs out of the picture, a face height
        # below the rectangle.
        return (r.x <= KEYED_EDGE_REACH * w or r.x2 >= (1 - KEYED_EDGE_REACH) * w
                or box[1] <= 0.5 * box[3]
                or r.y2 + box[3] >= (1 - KEYED_EDGE_REACH) * h)

    def inner(rect: Rect) -> np.ndarray:
        dx, dy = max(1, int(rect.w * 0.06)), max(1, int(rect.h * 0.06))
        return evidence.change[rect.y + dy:rect.y2 - dy, rect.x + dx:rect.x2 - dx]

    def stands_apart(rect: Rect) -> bool:
        # The room in a camera is calm and the game around it is not: the proof for a border that is hard to see.
        band = max(4, int(rect.w * 0.08))
        around = np.zeros((h, w), bool)
        around[max(0, rect.y - band):rect.y2 + band, max(0, rect.x - band):rect.x2 + band] = True
        around[rect.y:rect.y2, rect.x:rect.x2] = False
        if not around.any() or not inner(rect).size:
            return False
        outside = float(evidence.change[around].mean())
        return outside >= PATIENT_OUTSIDE_CHANGE and float(inner(rect).mean()) <= PATIENT_CALM_RATIO * outside

    for patient in (False, True):
        for candidate in candidates + seldom:
            rect = find_facecam_rect(evidence, candidate.box, patient=patient)
            if rect is None or not alive(candidate.box):
                continue
            # A camera shows a person, who moves. A channel logo or a drawn avatar in a frame does not.
            if not inner(rect).size or float((inner(rect) > MOVING_CHANGE_RATE).mean()) < MIN_CAMERA_MOTION:
                continue
            if patient and not (stands_apart(rect) or always_there(rect, PATIENT_LINE_PERSISTENCE)):
                continue
            if not patient and candidate in seldom and not always_there(rect, LINE_PERSISTENCE):
                continue
            facecam, face_box = rect, candidate.box
            break
        if facecam is not None:
            break
    if facecam is None:
        for candidate in candidates + seldom:
            rect = find_quiet_facecam(evidence, candidate.box) if fx_env.aim_enabled() and alive(candidate.box) else None
            if rect is not None and float((inner(rect) > FACE_PIXEL_CHANGE_RATE).mean()) >= MIN_CAMERA_MOTION:
                facecam, face_box = rect, candidate.box
                break

    if facecam is not None and face_box is not None and not fx_env.fleece_job():
        facecam = without_game_strip(evidence, facecam, face_box)

    round_camera = False
    if facecam is None:
        # No rectangle: the camera may be shown in a circle.
        for candidate in candidates + seldom:
            if not alive(candidate.box):
                continue
            circle = find_round_camera(evidence, candidate.box)
            if circle is None:
                continue
            rect = round_camera_rect(circle, w, h)
            if not inner(rect).size or float((inner(rect) > MOVING_CHANGE_RATE).mean()) < MIN_CAMERA_MOTION:
                continue
            facecam, face_box, round_camera = rect, candidate.box, True
            break

    regions, crosshair, hud_mask = find_hud_regions(
        evidence if facecam is None or fx_env.fleece_job() else evidence_with_hud(evidence, facecam), facecam)
    keyed = [t for t in candidates if keyed_streamer(t.box)]
    if facecam is None and keyed and regions and float(hud_mask.sum()) / float(w * h) >= MIN_HUD_EDGE_FRACTION:
        # No rectangle, but a head that stays put over a game that draws a HUD: a streamer with the background
        # keyed out. The top panel shows head and shoulders with the game behind them.
        # Streamers sitting side by side share the panel: left out of it, the second one reads as a person on
        # screen and the clip is not laid out as gameplay at all.
        beside = [
            t.box for t in fixed_face_tracks(faces, w, h)
            if t.presence >= KEYED_GROUP_MIN_PRESENCE and alive(t.box)
        ]
        facecam, face_box = group_camera_rect(keyed_group(keyed[0].box, beside), w, h)
        virtual = True
        regions, crosshair, hud_mask = find_hud_regions(evidence, facecam)
    if facecam is not None:
        # A name plate or ornament drawn on the camera's frame belongs to the camera, not to the game: lifted into
        # the gameplay panel it is a stray sticker. It sits just above or below the camera, within its width,
        reach = CAM_DECORATION_REACH * w

        def decoration(r: Rect) -> bool:
            across = min(r.x2, facecam.x2) - max(r.x, facecam.x)
            gap = max(facecam.y - r.y2, r.y - facecam.y2, 0)
            if across >= 0.6 * min(r.w, facecam.w) and gap <= reach:
                return True
            # ... or beside it, along its height: a frame's side bar, the strip between the camera and the edge.
            along = min(r.y2, facecam.y2) - max(r.y, facecam.y)
            side_gap = max(facecam.x - r.x2, r.x - facecam.x2, 0)
            return along >= 0.6 * min(r.h, facecam.h) and side_gap <= reach

        regions = [r for r in regions if not decoration(r)]

    # A pictured face over the game with no camera on screen: the channel's logo or the streamer's avatar. It is
    # lifted out as a sticker; the persistent edges it produced are not HUD.
    sticker = None
    if facecam is None:
        for t in tracks:
            if t.presence >= FACECAM_MIN_PRESENCE and not alive(t.box):
                sticker = sticker_region(evidence, t.box)
                if sticker is not None:
                    break
    if sticker is not None:
        mark = sticker[0]

        def on_sticker(r: Rect) -> bool:
            ix = min(r.x2, mark.x2) - max(r.x, mark.x)
            iy = min(r.y2, mark.y2) - max(r.y, mark.y)
            return ix > 0 and iy > 0 and ix * iy >= 0.3 * min(r.w * r.h, mark.w * mark.h)

        regions = [r for r in regions if not on_sticker(r)]

    world = np.ones((h, w), bool)
    if facecam is not None:
        world &= ~_rect_mask((h, w), [facecam])
    hud_edge_fraction = float(hud_mask.sum()) / float(w * h)
    world_only = world & ~_rect_mask((h, w), regions)
    moving_fraction = float((evidence.change[world_only] > MOVING_CHANGE_RATE).mean()) if world_only.any() else 0.0

    frame_area = float(w * h)
    # A face in a logo or an avatar is nobody on screen: it is left out of the count of people.
    pictures = [t.box for t in tracks if t.presence >= FACECAM_MIN_PRESENCE and not alive(t.box)]
    outside = 0
    for boxes in faces:
        for x, y, bw, bh in boxes:
            if bw * bh / frame_area < OUTSIDE_FACE_MIN_AREA:
                continue
            cx, cy = x + bw / 2, y + bh / 2
            if any(px <= cx <= px + pw and py <= cy <= py + ph for px, py, pw, ph in pictures):
                continue
            if facecam is not None and facecam.x <= cx <= facecam.x2 and facecam.y <= cy <= facecam.y2:
                continue
            outside += 1
            break
    outside_rate = outside / max(1, len(faces))

    # A circle has no straight borders to look for in each sample; like a keyed-out head, the face says it is there.
    unframed = virtual or round_camera
    bordered = None if unframed else facecam
    host = None
    if facecam is not None and face_box is not None:
        for other in fixed_face_tracks(faces, w, h):
            cx, cy = other.box[0] + other.box[2] / 2, other.box[1] + other.box[3] / 2
            inside = facecam.x <= cx <= facecam.x2 and facecam.y <= cy <= facecam.y2
            if inside or other.presence < FACECAM_MIN_PRESENCE or other.box[3] <= face_box[3]:
                continue
            # Over a game that draws a HUD, a larger face that stays put is a character (a cutscene, a
            # conversation, the driver seen from behind). One persistent graphic is not a HUD: a watermark, a
            # lower third. Without a HUD the face has to be there for nearly the whole clip, clearly larger
            # and alive: then somebody is being filmed.
            if (len(regions) >= HOST_HUD_REGIONS or crosshair) and not virtual:
                continue
            if (other.presence >= HOST_MIN_PRESENCE and other.box[3] >= HOST_MIN_SIZE * face_box[3]
                    and alive(other.box)):
                host = other
                break
    # ... or is seen now and then, or too close to be tracked: any face larger than the camera's own, outside it.
    larger_outside = 0.0
    if facecam is not None and face_box is not None:
        seen = 0
        for boxes in faces:
            for x, y, bw, bh in boxes:
                cx, cy = x + bw / 2, y + bh / 2
                if bh > face_box[3] * 1.2 and not (facecam.x <= cx <= facecam.x2 and facecam.y <= cy <= facecam.y2):
                    seen += 1
                    break
        larger_outside = seen / max(1, len(faces))
    valid = layout_valid_samples(evidence, hud_mask, bordered)
    if unframed and len(faces) == len(valid) and len(valid) >= 7:
        # No rectangle to check: the head itself says whether the streamer is on screen. Gone for a stretch
        # (an edit cuts to the game alone), the panel would show the game twice.
        seen = np.array([
            any(facecam.x <= bx + bw / 2 <= facecam.x2 and facecam.y <= by + bh / 2 <= facecam.y2
                for bx, by, bw, bh in boxes)
            for boxes in faces
        ], dtype=np.uint8)
        padded = np.pad(seen, 3, mode="edge")
        valid &= np.array([np.median(padded[i:i + 7]) for i in range(len(seen))]) > 0
    # Fleece's clips keep the rule above: there the HUD and the camera go together.
    own_camera = facecam is not None and face_box is not None and not virtual and not fx_env.fleece_job()
    check_masks = layout_check_masks(evidence, hud_mask, bordered)
    hud_gone: List[Tuple[float, float]] = []
    hud_masks: List[np.ndarray] = []
    face_reach: Optional[Box] = None

    def spans_without(there: np.ndarray) -> List[Tuple[float, float]]:
        return (fallback_ranges_within(there, evidence.times, spans) if spans
                else fallback_ranges(there, evidence.times, duration))

    if own_camera:
        inside = face_samples_inside(faces, facecam, face_box)
        valid, hud_there = camera_samples(evidence, hud_mask, facecam, inside, framed=not round_camera)
        hud_gone = spans_without(hud_there)
        hud_masks = layout_check_masks(evidence, hud_mask, None)
        check_masks = layout_check_masks(evidence, np.zeros_like(hud_mask), bordered) or check_masks
        if heads := [box for boxes in inside for box in boxes]:
            edges = np.array([(x, y, x + bw, y + bh) for x, y, bw, bh in heads])
            low, high = np.percentile(edges, HEAD_REACH, axis=0)
            face_reach = (low[0] * sx, low[1] * sy, (high[2] - low[0]) * sx, (high[3] - low[1]) * sy)
    valid_fraction = float(valid.mean()) if len(valid) else 0.0

    def to_source(r: Rect, inset: int = 0) -> Rect:
        x0 = clamp_even(int(round((r.x + inset) * sx)), 0, width - 2)
        y0 = clamp_even(int(round((r.y + inset) * sy)), 0, height - 2)
        x1 = clamp_even(int(round((r.x2 - inset) * sx)), x0 + 2, width)
        y1 = clamp_even(int(round((r.y2 - inset) * sy)), y0 + 2, height)
        return Rect(x0, y0, x1 - x0, y1 - y0)

    profile = GamingProfile(
        width=width, height=height, is_gaming=False, reason="",
        facecam=to_source(facecam, inset=0 if virtual else FACECAM_INSET) if facecam is not None else None,
        face=(face_box[0] * sx, face_box[1] * sy, face_box[2] * sx, face_box[3] * sy) if face_box else None,
        hud=[to_source(r) for r in regions], crosshair=crosshair,
        moving_fraction=moving_fraction, hud_edge_fraction=hud_edge_fraction,
        outside_face_rate=outside_rate, valid_fraction=valid_fraction,
        fallback_ranges=spans_without(valid), check_masks=check_masks,
        face_reach=face_reach, hud_gone=hud_gone, hud_masks=hud_masks,
        virtual_camera=virtual, active=[(float(a), float(b)) for a, b in spans] if spans else [],
    )
    # A channel's own graphic over moving footage is a stream already: one HUD element beside it is enough.
    needed = MIN_HUD_REGIONS_WITH_FACECAM if facecam is not None or sticker is not None else MIN_HUD_REGIONS

    def anchored(r: Rect) -> bool:
        # A game pins its HUD to the edges of the screen. Labels on a drawn map, signs in a panning shot and
        # captions sit anywhere.
        reach_x, reach_y = HUD_ANCHOR_REACH * w, HUD_ANCHOR_REACH * h
        return r.x <= reach_x or r.x2 >= w - reach_x or r.y <= reach_y or r.y2 >= h - reach_y
    if sticker is not None:
        profile.sticker, profile.sticker_mask = to_source(sticker[0]), sticker[1]
    splits = split_screen_ranges(evidence, duration) if facecam is None and track is None else []
    inset = (facecam is not None and not virtual and face_box is not None
             and face_box[2] * face_box[3] <= CALM_PICTURE_FACE_MAX_AREA * w * h)
    if len(evidence.edges) < MIN_SAMPLES:
        profile.reason = "too_short"
    elif moving_fraction < MIN_MOVING_FRACTION and not inset:
        profile.reason = "static_picture"
    elif moving_fraction < MIN_MOVING_FRACTION and inset and larger_outside > MAX_OUTSIDE_FACE_RATE:
        # A calm picture with someone larger than the inset on screen: an interview with a guest thumbnail.
        # (Over a moving game, larger faces are the game's own characters and do not count.)
        profile.reason = "people_on_screen"
    elif moving_fraction < MIN_MOVING_FRACTION_WITH_FACECAM and host is None:
        # The game stands still beside the camera: camera on top, the detailed part of the picture below.
        profile.is_gaming = True
        profile.reason = "facecam_still"
        focus, profile.focus_fill = still_focus(evidence, facecam)
        if ((fx_env.aim_enabled() or not fx_env.fleece_job()) and not profile.focus_fill
                and focus.w > 0.75 * w and still_scene(evidence, facecam)):
            # A room, a street: its middle fills the panel, like the game in motion would.
            panel_h = CANVAS_H - facecam_crop(profile.facecam, profile.face, reach=profile.face_reach)[1]
            focus, profile.focus_fill = scene_focus(evidence, facecam, CANVAS_W / panel_h), True
        profile.focus = to_source(focus)
        profile.hud, profile.hud_gone = [], []
    elif (splits and sum(b - a for a, b in splits) >= SPLIT_MIN_FRACTION * duration
          and outside_rate <= MAX_OUTSIDE_FACE_RATE):
        # Two pictures side by side with nobody on screen: a comparison. The halves are stacked while the
        # screen is split, and the middle of the picture fills the frame in between.
        profile.is_gaming = True
        profile.reason = "split_screen"
        profile.split_ranges = splits
        profile.hud, profile.fallback_ranges, profile.check_masks = [], [], []
    elif (facecam is None or virtual) and outside_rate > MAX_OUTSIDE_FACE_RATE:
        # With a camera rectangle found, other faces are the game's own (cutscenes, photoreal characters).
        profile.reason = "people_on_screen"
    elif host is not None:
        # Someone else sits still on screen for most of the clip, larger than the camera's face: a reaction or
        # a podcast with a small inset, not a game.
        profile.reason = "people_on_screen"
    elif (facecam is None or virtual) and (
        len(regions) < needed or hud_edge_fraction < MIN_HUD_EDGE_FRACTION
        or (facecam is None and sticker is None and not crosshair
            and sum(anchored(r) for r in regions) < MIN_ANCHORED_HUD_REGIONS)
    ):
        # A camera inset over a moving picture is a stream whether or not the game draws a HUD (story missions).
        profile.reason = "no_hud"
    elif valid_fraction < (MIN_VALID_FRACTION_WITH_FACECAM if facecam is not None else MIN_VALID_FRACTION):
        profile.reason = "layout_changes"
    else:
        profile.is_gaming = True
        profile.reason = "facecam_hud" if facecam is not None else "hud"
    return profile


def camera_timeline(tracks: Sequence[FaceTrack], count: int) -> List[Tuple[int, int, int]]:
    """Which camera each sample belongs to: runs of (track index, first sample, last sample).

    A sample with two tracked faces goes to the one seen most. Samples without a tracked face go to the camera
    around them (it is hidden for a cutscene), or are shared between the cameras before and after.
    """
    label = np.full(count, -1, dtype=np.int64)
    for k in range(len(tracks) - 1, -1, -1):
        label[np.asarray(tracks[k].samples, dtype=np.int64)] = k
    known = np.flatnonzero(label >= 0)
    if not len(known):
        return []
    label[:known[0]] = label[known[0]]
    label[known[-1] + 1:] = label[known[-1]]
    for a, b in zip(known[:-1], known[1:]):
        if b - a > 1:
            middle = b if label[a] == label[b] else (a + b + 1) // 2
            label[a + 1:middle] = label[a]
            label[middle:b] = label[b]

    def runs_of(values: np.ndarray) -> List[Tuple[int, int, int]]:
        out: List[Tuple[int, int, int]] = []
        start = 0
        for i in range(1, count + 1):
            if i == count or values[i] != values[start]:
                out.append((int(values[start]), start, i - 1))
                start = i
        return out

    runs = runs_of(label)
    while len(runs) > 1:
        short = min(range(len(runs)), key=lambda r: runs[r][2] - runs[r][1])
        k, first, last = runs[short]
        if last - first + 1 >= SEGMENT_MIN_RUN_SAMPLES:
            break
        # A stray detection: it takes the camera of the longer run beside it.
        beside = [r for r in (short - 1, short + 1) if 0 <= r < len(runs)]
        keep = max(beside, key=lambda r: runs[r][2] - runs[r][1])
        label[first:last + 1] = runs[keep][0]
        runs = runs_of(label)
    return runs


def find_cut(
    path: Path,
    start: float,
    end: float,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> float:
    """The hard cut between two samples that show different cameras, to the frame."""
    if end - start > CUT_SEARCH_SECONDS or end <= start:
        return (start + end) / 2
    w, h = 160, 90
    cmd = _window_decode_command(
        path,
        f"fps={REFINE_FPS},scale={w}:{h}",
        "gray",
        win_start=start,
        win_duration=end - start + 1 / REFINE_FPS,
        clip_start=clip_start,
        clip_duration=clip_duration,
        keep_ranges=keep_ranges,
        output_offsets=output_offsets,
    )
    result = subprocess.run(cmd, capture_output=True, timeout=120)
    count = len(result.stdout) // (w * h) if result.returncode == 0 else 0
    if count < 2:
        return (start + end) / 2
    frames = np.frombuffer(result.stdout[:count * w * h], dtype=np.uint8).reshape(count, h, w).astype(np.int16)
    change = np.abs(frames[1:] - frames[:-1]).mean(axis=(1, 2))
    # Half a frame before the first frame of the new camera: the switch is then exact however the time is rounded.
    return start + (int(np.argmax(change)) + 0.5) / REFINE_FPS


def sample_spans(
    path: Path,
    spans: Sequence[Tuple[float, float]],
    proc_w: int,
    proc_h: int,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> Tuple[List[float], np.ndarray]:
    """Frames of a few short spans, sampled densely enough to classify them on their own."""
    total = sum(b - a for a, b in spans)
    fps = min(SEGMENT_MAX_SAMPLE_FPS, max(MAX_SAMPLE_FPS, (MIN_SAMPLES + 2) / max(total, 1e-3)))
    fps = min(fps, MAX_SAMPLES / max(total, 1e-3))  # a long camera is never more frames than the whole-clip sample
    times: List[float] = []
    chunks: List[np.ndarray] = []
    size = proc_w * proc_h * 3
    for a, b in spans:
        cmd = _window_decode_command(
            path,
            f"fps={fps:.4f},scale={proc_w}:{proc_h}",
            "bgr24",
            win_start=a,
            win_duration=b - a,
            clip_start=clip_start,
            clip_duration=clip_duration,
            keep_ranges=keep_ranges,
            output_offsets=output_offsets,
        )
        result = subprocess.run(cmd, capture_output=True, timeout=300)
        if result.returncode != 0:
            raise RuntimeError("gaming analysis decode failed")
        count = len(result.stdout) // size
        chunks.append(np.frombuffer(result.stdout[:count * size], dtype=np.uint8).reshape(count, proc_h, proc_w, 3))
        times.extend(a + i / fps for i in range(count))
    return times, np.concatenate(chunks) if chunks else np.zeros((0, proc_h, proc_w, 3), np.uint8)


def analyze_camera_segments(
    path: Path,
    width: int,
    height: int,
    duration: float,
    times: Sequence[float],
    frames: np.ndarray,
    faces: Sequence[Sequence[Box]],
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> List[GamingProfile]:
    """One profile per camera when the clip shows several: a compilation of streamers, or one streamer whose
    camera changes size or place. Each camera is classified from its own part of the clip.
    """
    slice_kw: Dict[str, Any] = {}
    if keep_ranges and len(keep_ranges) >= 2:
        slice_kw["keep_ranges"] = keep_ranges
        if output_offsets is not None:
            slice_kw["output_offsets"] = output_offsets
    elif clip_duration is not None:
        slice_kw["clip_start"] = clip_start
        slice_kw["clip_duration"] = clip_duration
    h, w = frames.shape[1:3]
    tracks = fixed_face_tracks(faces, w, h)
    runs = camera_timeline(tracks, len(frames))
    if len({k for k, _, _ in runs}) < 2:
        return []
    bounds = [0.0]
    for (_, _, last), (_, first, _) in zip(runs[:-1], runs[1:]):
        bounds.append(find_cut(path, times[last], times[first], **slice_kw))
    bounds.append(duration)
    spans_of: Dict[int, List[Tuple[float, float]]] = {}
    for n, (k, _, _) in enumerate(runs):
        if bounds[n + 1] > bounds[n]:
            spans_of.setdefault(k, []).append((bounds[n], bounds[n + 1]))

    profiles: List[GamingProfile] = []
    for k, spans in spans_of.items():
        total = sum(b - a for a, b in spans)
        if total < SEGMENT_MIN_SECONDS:
            continue
        chosen = [i for i, t in enumerate(times) if any(a <= t < b for a, b in spans)]
        if len(chosen) >= MIN_SAMPLES:
            part_times, part_frames = [times[i] for i in chosen], frames[chosen]
            part_faces: Sequence[Sequence[Box]] = [faces[i] for i in chosen]
        else:
            part_times, part_frames = sample_spans(path, spans, w, h, **slice_kw)
            part_faces = detect_faces(part_frames)
        if len(part_frames) < 2:
            continue
        # The same head, found again in this camera's own samples.
        ux, uy, uw, uh = tracks[k].box
        same = [
            t for t in fixed_face_tracks(part_faces, w, h)
            if abs(t.box[0] + t.box[2] / 2 - ux - uw / 2) <= uw * 0.9 and abs(t.box[1] + t.box[3] / 2 - uy - uh / 2) <= uh * 0.9
        ]
        track = same[0] if same and same[0].presence >= FACECAM_MIN_PRESENCE else None
        if track is None:
            continue
        profile = classify_gaming(
            measure_frames(part_frames, part_times), part_faces, width, height, total, track=track, spans=spans,
        )
        if profile.is_gaming and (profile.fallback_ranges or profile.hud_gone) and len(part_times) > 1:
            edges = [t for span in spans for t in span]
            refine_switches(path, profile, duration, part_times[1] - part_times[0], fixed=edges, **slice_kw)
        profiles.append(profile)
    return profiles


def _can_skip_face_detection(evidence: FrameEvidence, duration: float) -> bool:
    """True when frame evidence has no persistent HUD, camera border, or split divider.

    Without persistent lines (or a calm-vs-moving camera boundary) and without a
    centre split line, ``classify_gaming`` can never accept the clip — skipping
    90x 960px YuNet inference saves >1s per non-gaming clip with zero false negatives.
    """
    if len(evidence.edges) < MIN_SAMPLES:
        return True
    if split_screen_ranges(evidence, duration):
        return False
    if float((evidence.persist >= ROUND_CAMERA_LINE_PERSISTENCE).mean()) >= 0.002:
        return False
    calm = cv2.blur(evidence.change, (3, 3))
    if calm.shape[1] > 4 and bool((np.abs(calm[:, 4:] - calm[:, :-4]) >= CHANGE_STEP).any()):
        return False
    if calm.shape[0] > 4 and bool((np.abs(calm[4:, :] - calm[:-4, :]) >= CHANGE_STEP).any()):
        return False
    return True


def analyze_gaming_clip(
    path: Path,
    width: int,
    height: int,
    duration: float,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
    seen: Optional[Dict[str, Any]] = None,
) -> List[GamingProfile]:
    """The clip's profile: one for the whole clip, or one per camera when several take turns.
    ``seen`` receives what was looked at: ``evidence``, ``frames`` and, where they were looked for, ``faces``."""
    slice_kw: Dict[str, Any] = {}
    if keep_ranges and len(keep_ranges) >= 2:
        slice_kw["keep_ranges"] = keep_ranges
        if output_offsets is not None:
            slice_kw["output_offsets"] = output_offsets
    elif clip_duration is not None:
        slice_kw["clip_start"] = clip_start
        slice_kw["clip_duration"] = clip_duration
    times, frames = (
        sample_clip_frames(path, width, height, duration, **slice_kw)
        if slice_kw
        else sample_clip_frames(path, width, height, duration)
    )
    if len(frames) < 2:
        return []
    evidence = measure_frames(frames, times)
    if seen is not None:
        seen.update(evidence=evidence, frames=frames)
    picture = portrait_picture(frames, width, height)
    if detect_faces is _DEFAULT_DETECT_FACES and _can_skip_face_detection(evidence, duration):
        if picture is not None:
            return [picture_profile(picture, None, width, height)]
        moving_fraction = float((evidence.change > MOVING_CHANGE_RATE).mean())
        hud_edge_fraction = float((evidence.persist >= HUD_PERSISTENCE).mean())
        reason = "too_short" if len(evidence.edges) < MIN_SAMPLES else (
            "static_picture" if moving_fraction < MIN_MOVING_FRACTION else "no_hud"
        )
        return [
            GamingProfile(
                width=width,
                height=height,
                is_gaming=False,
                reason=reason,
                moving_fraction=moving_fraction,
                hud_edge_fraction=hud_edge_fraction,
            )
        ]
    faces = detect_faces(frames)
    if seen is not None:
        seen["faces"] = faces
    whole = classify_gaming(evidence, faces, width, height, duration)
    if picture is not None:
        # Already composed for a vertical screen: nothing is cut out of it, whatever it was classified as.
        return [picture_profile(picture, whole, width, height)]
    if whole.is_gaming and (whole.fallback_ranges or whole.hud_gone) and len(times) > 1:
        refine_switches(path, whole, duration, times[1] - times[0], **slice_kw)
    if whole.split_ranges and len(times) > 1:
        indices = [i for i, t in enumerate(times) if any(a <= t < b for a, b in whole.split_ranges)]
        whole.split_panes = _split_panes(frames[indices[::max(1, len(indices) // 12)]], whole)
        whole.split_ranges = refine_split_ranges(
            path, whole.split_ranges, duration, times[1] - times[0], evidence.shape, **slice_kw,
        )
        return [whole]
    del evidence
    try:
        cameras = analyze_camera_segments(
            path, width, height, duration, times, frames, faces, **slice_kw,
        )
    except Exception as exc:  # noqa: BLE001 - the whole-clip profile still stands
        logger.warning("Gaming camera segments failed (%s); using one layout", exc)
        cameras = []
    for profile in cameras:
        logger.info("Gaming camera: %s", profile.summary())
    cameras = sorted((c for c in cameras if c.is_gaming), key=lambda c: -c.shown_seconds(duration))[:MAX_CAMERA_LAYOUTS]
    shown = sum(c.shown_seconds(duration) for c in cameras)
    alone = whole.shown_seconds(duration) if whole.is_gaming else 0.0
    if cameras and shown >= MIN_VALID_FRACTION_WITH_FACECAM * duration and shown > alone + SEGMENT_MIN_GAIN * duration:
        return sorted(cameras, key=lambda c: c.active[0][0])
    return [whole]


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------

CALL_PANEL_MAX = 1340        # of whoever talks in a call: everybody else fills what is left, with no blurred gap


def facecam_crop(
    facecam: Rect, face: Optional[Box], height: Optional[int] = None, reach: Optional[Box] = None,
) -> Tuple[Rect, int]:
    """The part of the camera shown in the top panel, and the panel height (``height``, if that is given).

    The whole camera at full width when its shape allows; a taller or wider
    camera is cropped around the face so the panel stays about a third of the frame.
    With ``reach`` (everywhere the head goes) the crop holds all of it, and the panel is higher when it has to be.
    """
    natural = CANVAS_W * facecam.h / facecam.w
    panel_h = height or round_to_even(int(min(FACECAM_PANEL_MAX, max(FACECAM_PANEL_MIN, natural))))
    head: Optional[Tuple[float, float]] = None
    if reach is not None:
        size = face[3] if face is not None else reach[3]
        head = (max(facecam.y, reach[1] - HEAD_ROOM[0] * size), min(facecam.y2, reach[1] + reach[3] + HEAD_ROOM[1] * size))
        if height is None:
            needed = CANVAS_W * (head[1] - head[0]) / facecam.w
            panel_h = max(panel_h, round_to_even(int(min(BOARD_CAMERA_MAX, natural, np.ceil(needed) + 1))))
    aspect = CANVAS_W / panel_h
    cw, ch = facecam.w, facecam.h
    if cw / ch > aspect:
        cw = int(ch * aspect)
    else:
        ch = int(cw / aspect)
    cw, ch = round_to_even(cw), round_to_even(ch)
    if face is not None:
        fcx, fcy = face[0] + face[2] / 2, face[1] + face[3] / 2
    else:
        fcx, fcy = facecam.x + facecam.w / 2, facecam.y + facecam.h * 0.42
    x = clamp_even(int(fcx - cw / 2), facecam.x, max(facecam.x, facecam.x2 - cw))
    y = clamp_even(int(fcy - ch * 0.42), facecam.y, max(facecam.y, facecam.y2 - ch))
    if reach is not None and head is not None:
        # The chin and the far side first, the hair and the near side last: where not all of it fits, those are kept.
        x = clamp_even(int(min(max(x, reach[0] + reach[2] - cw), reach[0])), facecam.x, max(facecam.x, facecam.x2 - cw))
        y = clamp_even(int(min(max(y, head[1] - ch), head[0])), facecam.y, max(facecam.y, facecam.y2 - ch))
    return Rect(x, y, cw, ch), panel_h


def gameplay_crop(width: int, height: int, panel_h: int, facecam: Optional[Rect]) -> Rect:
    """Full-height crop of the screen centre (crosshair, or the character a follow camera keeps there).

    Slides sideways, a little, only to keep the camera inset out of the gameplay panel.
    """
    cw = round_to_even(min(width, int(round(height * CANVAS_W / panel_h))))
    x = (width - cw) // 2
    if facecam is not None:
        limit = int(width * CROP_SHIFT_MAX)
        if facecam.x + facecam.w / 2 < width / 2 and facecam.x2 > x:
            x = min(x + limit, facecam.x2, width - cw)
        elif facecam.x + facecam.w / 2 >= width / 2 and facecam.x < x + cw:
            x = max(x - limit, facecam.x - cw, 0)
    return Rect(clamp_even(x, 0, width - cw), 0, cw, round_to_even(height))


def crop_clear_of_camera(crop: Rect, facecam: Rect, width: int, height: int, panel_h: int) -> Rect:
    """``gameplay_crop``'s window when it still shows a piece of the camera, moved off it: further to the side, or to the
    rows above or below the camera, whichever changes the picture least. The middle of the screen always stays in it.
    A camera that leaves no such window keeps the crop as it was."""
    pad = int(np.ceil(CAMERA_FRAME * width / PROC_WIDTH))
    x0, x1, y0, y1 = facecam.x - pad, facecam.x2 + pad, facecam.y - pad, facecam.y2 + pad
    if x1 <= crop.x or x0 >= crop.x2 or y1 <= crop.y or y0 >= crop.y2:
        return crop
    options: List[Tuple[float, Rect]] = []

    def holds(start: float, size: float, middle: float) -> bool:
        return start + CROP_CENTRE_MARGIN * size <= middle <= start + (1 - CROP_CENTRE_MARGIN) * size

    for x in (round_to_even(x0 - crop.w - 1), round_to_even(x1 + 1)):
        if 0 <= x <= width - crop.w and holds(x, crop.w, width / 2):
            options.append((abs(x + crop.w / 2 - width / 2) / crop.w, Rect(x, 0, crop.w, crop.h)))
    for top, bottom in ((0, y0), (round_to_even(y1 + 1), height)):
        rows = round_to_even(bottom - top)
        if rows >= CROP_MIN_ROWS * height and holds(top, rows, height / 2):
            cw = clamp_even(int(round(rows * CANVAS_W / panel_h)), 2, width)
            options.append((1 - rows / height, Rect(clamp_even((width - cw) // 2, 0, width - cw), top, cw, rows)))
    return min(options, key=lambda option: option[0])[1] if options else crop


def _overlap(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> float:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h)


def place_hud(
    regions: Sequence[Rect], crop: Rect, width: int, panel_y: int, panel_h: int, height: Optional[int] = None,
) -> Tuple[List[Dict[str, Any]], List[Tuple[float, float, float, float]]]:
    """Where each HUD element goes on the canvas.

    Returns (cut-outs, occupied): cut-outs are elements the crop loses, slid
    inwards to the nearest panel edge at their own height; ``occupied`` also
    lists the elements still visible inside the crop (captions avoid both).

    A cut-out never covers the action (the lower middle of the panel, where a follow camera keeps the car or the
    character) and never the caption row. One at the side of the action is made as narrow as the strip beside it;
    one that would have to become unreadable for that, or sits across the middle, moves up or down out of the
    way when that is a short move and is left out otherwise.

    ``height`` is the screen's, for a crop that takes only some of its rows (``crop_clear_of_camera``): an element in
    the rows left out is one the crop loses.
    """
    scale = panel_h / crop.h
    top = crop.y if height else 0
    height = height or crop.h
    occupied: List[Tuple[float, float, float, float]] = []
    pending: List[Dict[str, Any]] = []
    for r in regions:
        visible = max(0, min(r.x2, crop.x2) - max(r.x, crop.x)) / r.w
        if crop.h < height:
            visible *= max(0, min(r.y2, crop.y2) - max(r.y, crop.y)) / r.h
        centre = (r.x + r.w / 2) / width
        anchor = "left" if centre < 0.4 else "right" if centre > 0.6 else "center"
        if visible >= (HUD_VISIBLE_CENTERED if anchor == "center" else HUD_VISIBLE_IN_CROP):
            x0, x1 = max(r.x, crop.x), min(r.x2, crop.x2)
            occupied.append(((x0 - crop.x) * scale, panel_y + (r.y - top) * scale, (x1 - x0) * scale, r.h * scale))
            continue
        if HUD_SIDE_BAND[0] <= (r.y + r.h / 2) / height <= HUD_SIDE_BAND[1]:
            continue
        pending.append({"source": r, "anchor": anchor})

    action_x = (CANVAS_W * (0.5 - ACTION_HALF_WIDTH), CANVAS_W * (0.5 + ACTION_HALF_WIDTH))
    action_y = (panel_y + ACTION_ROWS[0] * panel_h, panel_y + ACTION_ROWS[1] * panel_h)
    action = (action_x[0], action_y[0], action_x[1] - action_x[0], action_y[1] - action_y[0])
    # The row the captions take with what the crop itself shows: pasted elements keep out of it.
    caption = choose_caption_y(occupied, panel_y, panel_h)
    caption_y = ((caption - CAPTION_CLEAR[0]) * CANVAS_H, (caption + CAPTION_CLEAR[1]) * CANVAS_H)
    caption_x = (CANVAS_W * 0.1, CANVAS_W * 0.9)
    gutter = action_x[0] - 2 * GUTTER_MARGIN
    readable = HUD_MIN_FIT_SCALE * CANVAS_W / width

    def clear_of(x: float, w: float, y: float, h: float) -> Optional[int]:
        """The nearest top edge at which a w x h box at x covers neither the action nor the caption row."""
        blocked = []
        if x < action_x[1] and x + w > action_x[0]:
            blocked.append(action_y)
        if x < caption_x[1] and x + w > caption_x[0]:
            blocked.append(caption_y)
        lo, hi = float(panel_y), float(panel_y + panel_h - h)
        if all(y + h <= top or y >= bottom for top, bottom in blocked):
            return int(y)
        spots = [edge for top, bottom in blocked for edge in (top - h, bottom)]
        free = [spot for spot in spots
                if lo <= spot <= hi and all(spot + h <= top or spot >= bottom for top, bottom in blocked)]
        if not free:
            return None
        nearest = min(free, key=lambda spot: abs(spot - y))
        # Rounded away from what it clears: down for a box that sits above it, up for one below.
        moved = int(np.floor(nearest)) if nearest < y else int(np.ceil(nearest))
        return moved if abs(moved - y) <= HUD_MAX_SLIDE * panel_h else None

    def laid_out(factor: float) -> List[Dict[str, Any]]:
        k = min(scale, HUD_MAX_SCALE) * factor
        placed = []
        for item in pending:
            r: Rect = item["source"]
            kk = min(k, CANVAS_W * 0.96 / r.w)
            ow, oh = round_to_even(int(r.w * kk)), round_to_even(int(r.h * kk))
            if item["anchor"] == "left":
                ox = r.x * kk
            elif item["anchor"] == "right":
                ox = CANVAS_W - (width - r.x) * kk
            else:
                ox = CANVAS_W / 2 + (r.x + r.w / 2 - width / 2) * kk - ow / 2
            ox = int(min(max(0, ox), CANVAS_W - ow))
            # Same height on the panel as on the screen, so top elements stay on top and bars at the bottom.
            oy = panel_y + (r.y + r.h / 2) * panel_h / height - oh / 2
            oy = int(min(max(panel_y, oy), panel_y + panel_h - oh))
            if item["anchor"] != "center" and _overlap((ox, oy, ow, oh), action) > 0:
                # Beside the action: as wide as the strip between it and the frame edge, when that still reads.
                narrow = min(kk, gutter / r.w)
                if narrow >= readable:
                    kk = narrow
                    ow, oh = round_to_even(int(r.w * kk)), round_to_even(int(r.h * kk))
                    ox = GUTTER_MARGIN if item["anchor"] == "left" else CANVAS_W - GUTTER_MARGIN - ow
                    oy = int(min(max(panel_y, panel_y + (r.y + r.h / 2) * panel_h / height - oh / 2), panel_y + panel_h - oh))
            placed.append({**item, "x": ox, "y": oy, "w": ow, "h": oh, "scale": kk})
        return placed

    def collisions(placed: List[Dict[str, Any]]) -> List[Tuple[int, int]]:
        # Two cut-outs that touch, or nearly do, collide: each keeps half the gap around itself.
        air = HUD_MIN_GAP * CANVAS_W / 2
        hits = []
        for i in range(len(placed)):
            for j in range(i + 1, len(placed)):
                a, b = placed[i], placed[j]
                if _overlap((a["x"] - air, a["y"] - air, a["w"] + 2 * air, a["h"] + 2 * air),
                            (b["x"] - air, b["y"] - air, b["w"] + 2 * air, b["h"] + 2 * air)) > 0:
                    hits.append((i, j))
        return hits

    def settled(factor: float) -> List[Dict[str, Any]]:
        """``laid_out`` with every cut-out clear of the action and the caption row; one that cannot be is left out."""
        while True:
            placed = laid_out(factor)
            for index, item in enumerate(placed):
                top = clear_of(item["x"], item["w"], item["y"], item["h"])
                if top is None:
                    pending.pop(index)
                    break
                item["y"] = top
            else:
                return placed

    factor = 1.0
    placed = settled(factor)
    while collisions(placed) and factor > HUD_MIN_SCALE_FACTOR:
        factor = max(HUD_MIN_SCALE_FACTOR, factor - 0.1)
        placed = settled(factor)
    # Still touching: the smaller element of each pair gives way.
    while True:
        hits = collisions(placed)
        if not hits:
            break
        i, j = hits[0]
        drop = i if placed[i]["w"] * placed[i]["h"] < placed[j]["w"] * placed[j]["h"] else j
        pending.pop(drop)
        placed = settled(factor)

    # Cut-outs never take over the picture.
    kept: List[Dict[str, Any]] = []
    budget = HUD_MAX_PANEL_COVER * CANVAS_W * panel_h
    for item in sorted(placed, key=lambda p: p["w"] * p["h"]):
        rect = (item["x"], item["y"], item["w"], item["h"])
        if item["w"] * item["h"] > budget:
            continue
        budget -= item["w"] * item["h"]
        kept.append(item)
        occupied.append(rect)
    kept.sort(key=lambda p: (p["y"], p["x"]))
    return kept, occupied


def choose_caption_y(
    occupied: Sequence[Tuple[float, float, float, float]], panel_y: int, panel_h: int,
) -> float:
    """Caption centre (canvas fraction): the first row below the action that crosses no HUD element."""
    centre_zone = (CANVAS_W * 0.3, panel_y + panel_h * 0.44, CANVAS_W * 0.4, panel_h * 0.12)
    best, best_cost = CAPTION_CANDIDATES[0], None
    for candidate in CAPTION_CANDIDATES:
        band = (CANVAS_W * 0.1, (candidate - CAPTION_BAND / 2) * CANVAS_H, CANVAS_W * 0.8, CAPTION_BAND * CANVAS_H)
        if band[1] < panel_y:
            continue
        cost = sum(_overlap(band, rect) for rect in list(occupied) + [centre_zone])
        if best_cost is None or cost < best_cost - 1e-6:
            best, best_cost = candidate, cost
        if cost == 0:
            break
    return best


def _between(ranges: Sequence[Tuple[float, float]]) -> str:
    return "+".join(f"between(t\\,{a:.3f}\\,{b:.3f})" for a, b in ranges)


def _minus(ranges: Sequence[Tuple[float, float]], holes: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
    out = [(a, b) for a, b in ranges if b > a]
    for lo, hi in holes:
        out = [piece for a, b in out for piece in ((a, min(b, lo)), (max(a, hi), b)) if piece[1] > piece[0]]
    return out


def _compose(profile: GamingProfile, tag: str, out: str) -> Dict[str, Any]:
    """One camera's layout as filter lines reading ``[<tag>_*]`` copies of the source and ending in ``out``."""
    width, height = profile.width, profile.height
    if profile.facecam is not None:
        left = None
        if profile.reason == "call" and profile.focus is not None:
            everybody = CANVAS_W * profile.focus.h / profile.focus.w
            left = round_to_even(int(min(CALL_PANEL_MAX, max(FACECAM_PANEL_MIN, CANVAS_H - everybody))))
        elif profile.reason == "screen_with_camera" and profile.focus is not None and profile.focus_fill:
            # A chess board is as wide as it is high: the camera gets what is left, and no column of it is cut off.
            whole = CANVAS_H - CANVAS_W * profile.focus.h / profile.focus.w
            if whole > facecam_crop(profile.facecam, profile.face, reach=profile.face_reach)[1]:
                left = round_to_even(int(min(BOARD_CAMERA_MAX, whole)))
        cam, cam_h = facecam_crop(profile.facecam, profile.face, left, profile.face_reach)
        panel_y, panel_h = cam_h, CANVAS_H - cam_h
    else:
        cam, cam_h = None, 0
        panel_y, panel_h = (CANVAS_H - GAMEPLAY_ONLY_HEIGHT) // 2, GAMEPLAY_ONLY_HEIGHT
    fitted: Optional[Tuple[int, int]] = None
    screen: Optional[int] = None
    if profile.focus is not None:
        crop, fitted = still_crop(profile.focus, width, height, panel_h, fill=profile.focus_fill,
                                  avoid=profile.facecam)
    else:
        # A keyed-out streamer and a pictured logo sit over the game: the crop slides off them where it can,
        # so neither is shown twice or cut in half.
        aside = profile.facecam if cam else profile.sticker
        if profile.virtual_camera and aside is not None and not (
                aside.x <= KEYED_EDGE_REACH * width or aside.x2 >= (1 - KEYED_EDGE_REACH) * width):
            aside = None        # a keyed-out head away from the sides is in the game's picture: nothing to step off
        crop = gameplay_crop(width, height, panel_h, aside)
        if cam is None and aside is not None and min(crop.x2, aside.x2) > max(crop.x, aside.x):
            # A logo is stepped off only when that frees it. One the shifted crop would still cut stays in
            # the centred picture, whole or as it was.
            crop = gameplay_crop(width, height, panel_h, None)
        if cam is not None and not profile.virtual_camera and not fx_env.fleece_job():
            clear = crop_clear_of_camera(crop, profile.facecam, width, height, panel_h)
            screen = crop.h if clear.h < crop.h else None
            crop = clear
    cutouts, occupied = place_hud(profile.hud, crop, width, panel_y, panel_h, screen)

    inputs = [f"{tag}_game"] + ([f"{tag}_cam"] if cam else []) + [f"{tag}_h{i}" for i in range(len(cutouts))]
    sharpen = f",{UPSCALE_SHARPEN_FILTER}" if crop.w < CANVAS_W else ""
    if profile.lift > 1:
        sharpen += _in_the_dark(profile.lift, *profile.ground)
    if fitted is not None:
        # Wider than the panel: shown whole across the width, over a blurred copy of itself.
        fit_w, fit_h = fitted
        blur_w = 180
        blur_h = round_to_even(max(2, panel_h // 6))
        inputs.append(f"{tag}_fill")
        lines = [
            f"[{tag}_fill]crop={crop.w}:{crop.h}:{crop.x}:{crop.y},scale={blur_w}:{blur_h}:"
            f"force_original_aspect_ratio=increase:flags=fast_bilinear,crop={blur_w}:{blur_h},"
            f"boxblur=4:2,eq=brightness=-0.12,scale={CANVAS_W}:{panel_h}:flags=fast_bilinear[{tag}_blur]",
            f"[{tag}_game]crop={crop.w}:{crop.h}:{crop.x}:{crop.y},"
            f"scale={fit_w}:{fit_h}:flags=lanczos{sharpen},setsar=1[{tag}_fitted]",
            f"[{tag}_blur][{tag}_fitted]overlay={(CANVAS_W - fit_w) // 2}:{(panel_h - fit_h) // 2},setsar=1[{tag}_p0]",
        ]
    else:
        lines = [
            f"[{tag}_game]crop={crop.w}:{crop.h}:{crop.x}:{crop.y},"
            f"scale={CANVAS_W}:{panel_h}:flags=lanczos{sharpen},setsar=1[{tag}_p0]"
        ]
    title_top = cam_h if cam else HOOK_TITLE_TOP * CANVAS_H
    title_bottom = title_top + HOOK_TITLE_REACH * CANVAS_H
    for i, item in enumerate(cutouts):
        r: Rect = item["source"]
        # A cut-out under the hook title is pasted once the title has gone.
        under_title = item["y"] < title_bottom and item["y"] + item["h"] > title_top
        item["from"] = STICKER_FROM_SECONDS if under_title else 0.0
        shown = [f"gte(t,{item['from']:g})"] if item["from"] else []
        if profile.hud_gone:
            shown.append(f"not({_between(profile.hud_gone)})")
        wait = f":enable='{'*'.join(shown)}'" if shown else ""
        lines.append(f"[{tag}_h{i}]crop={r.w}:{r.h}:{r.x}:{r.y},scale={item['w']}:{item['h']}:flags=lanczos[{tag}_c{i}]")
        lines.append(f"[{tag}_p{i}][{tag}_c{i}]overlay={item['x']}:{item['y'] - panel_y}{wait}[{tag}_p{i + 1}]")
    panel = f"[{tag}_p{len(cutouts)}]"
    mark = profile.sticker
    # The sticker goes up only when the crop does not show the picture where it is: it cannot be taken out
    # of the game, and twice is worse than once. (_compose already slid the crop off a picture at its edge.)
    if mark is not None and profile.sticker_mask and cam is None and (mark.x2 <= crop.x or mark.x >= crop.x2):
        cols, rows, cells = profile.sticker_mask
        out_w = clamp_even(int(round(min(CANVAS_W * STICKER_WIDTH, mark.w * STICKER_MAX_SCALE))), 2, CANVAS_W)
        out_h = clamp_even(int(round(out_w * mark.h / mark.w)), 2, CANVAS_H)
        top = panel_y + int(CANVAS_H * STICKER_TOP)
        side = int(CANVAS_W * STICKER_SIDE)
        spots = [CANVAS_W - side - out_w, side]
        if mark.x + mark.w / 2 < width / 2:
            spots.reverse()                                          # on the side it came from, if that is free
        free = [x for x in spots if not any(_overlap((x, top, out_w, out_h), box) > 0 for box in occupied)]
        if free:
            x = free[0]
            inputs += [f"{tag}_st", f"{tag}_sm"]
            boxes = ",".join(f"drawbox=x={cx}:y={cy}:w={cw}:h={ch}:color=white:t=fill" for cx, cy, cw, ch in cells)
            lines += [
                # The mask is drawn on a copy of the picture so it runs as long as the clip does.
                f"[{tag}_sm]crop={2 * cols}:{2 * rows}:0:0,scale={cols}:{rows}:out_range=tv,format=yuv444p,"
                f"drawbox=x=0:y=0:w={cols}:h={rows}:color=black:t=fill,{boxes},"
                f"scale={out_w}:{out_h}:flags=bilinear,format=gray[{tag}_sk]",
                f"[{tag}_st]crop={mark.w}:{mark.h}:{mark.x}:{mark.y},scale={out_w}:{out_h}:flags=lanczos,"
                f"format=yuv444p[{tag}_sc]",
                f"[{tag}_sc][{tag}_sk]alphamerge[{tag}_sa]",
                f"{panel}[{tag}_sa]overlay={x}:{top - panel_y}:enable='gte(t,{STICKER_FROM_SECONDS:g})'[{tag}_ps]",
            ]
            panel = f"[{tag}_ps]"
            occupied = list(occupied) + [(x, top, out_w, out_h)]
    if cam:
        lines.append(
            f"[{tag}_cam]crop={cam.w}:{cam.h}:{cam.x}:{cam.y},"
            f"scale={CANVAS_W}:{cam_h}:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1[{tag}_top]"
        )
        lines.append(f"[{tag}_top]{panel}vstack=inputs=2{out}")
    elif panel_h == CANVAS_H:
        lines.append(f"{panel}null{out}")
    else:
        lines.append(f"{panel}pad={CANVAS_W}:{CANVAS_H}:0:{panel_y}:black{out}")
    report = {
        "facecam": cam.as_list() if cam else None,
        **({"call": True} if profile.reason == "call" else {}),
        "facecam_panel": [0, 0, CANVAS_W, cam_h] if cam else None,
        "gameplay": crop.as_list(),
        "gameplay_panel": [0, panel_y, CANVAS_W, panel_h],
        "foreground_height": cam_h + (fitted[1] if fitted else panel_h),
        "hud": [{"source": item["source"].as_list(), "at": [item["x"], item["y"], item["w"], item["h"]],
                 **({"from": item["from"]} if item["from"] else {}),
                 **({"hidden": [[round(a, 3), round(b, 3)] for a, b in profile.hud_gone]} if profile.hud_gone else {})}
                for item in cutouts],
        "crosshair": profile.crosshair,
        **({} if profile.game else {"game": False}),
        **({"commented": True} if profile.commented else {}),
    }
    return {"inputs": inputs, "lines": lines, "report": report, "occupied": occupied,
            "cam_h": cam_h, "panel_y": panel_y, "panel_h": panel_h}


def still_crop(
    focus: Rect, width: int, height: int, panel_h: int, fill: bool = False, avoid: Optional[Rect] = None
) -> Tuple[Rect, Optional[Tuple[int, int]]]:
    """How a still picture's detailed part goes into the gameplay panel: (crop, fitted size or None).

    Narrower than the panel: the crop widens around it and fills the panel. Wider: more of the picture above and
    below is taken in. When the whole height is not enough, a picture whose subject is ``focus`` (``fill``) is
    cropped to the panel around it; any other is fitted to the panel width instead of cut. ``avoid`` is the
    camera, already shown on top: the crop steps off it sideways when the frame has the room.
    """
    aspect = CANVAS_W / panel_h
    cx, cy = focus.x + focus.w / 2, focus.y + focus.h / 2
    if focus.w <= focus.h * aspect:
        cw = clamp_even(int(round(focus.h * aspect)), 2, width)
        ch = clamp_even(int(round(cw / aspect)), 2, height)
    else:
        ch = int(round(focus.w / aspect))
        if ch > height and not fill:
            x = clamp_even(focus.x, 0, width - 2)
            cw = clamp_even(focus.w, 2, width - x)
            fit_h = clamp_even(int(round(CANVAS_W * height / cw)), 2, panel_h)
            return Rect(x, 0, cw, round_to_even(height)), (CANVAS_W, fit_h)
        if ch > height:
            ch = round_to_even(height)
            cw = clamp_even(int(round(ch * aspect)), 2, width)
        else:
            cw, ch = clamp_even(focus.w, 2, width), clamp_even(ch, 2, height)
    x = clamp_even(int(round(cx - cw / 2)), 0, width - cw)
    y = clamp_even(int(round(cy - ch / 2)), 0, height - ch)
    if avoid is not None and x < avoid.x2 and avoid.x < x + cw and y < avoid.y2 and avoid.y < y + ch:
        # Off the camera, as long as the subject stays in the picture: the shift ends where the focus would
        # leave the crop.
        clear = avoid.x2 if avoid.x + avoid.w / 2 < width / 2 else avoid.x - cw
        lowest, highest = max(0, focus.x2 - cw), min(width - cw, focus.x)
        if focus.w <= cw and lowest <= clear <= highest:
            x = clamp_even(clear, 0, width - cw)
    return Rect(x, y, cw, ch), None


PICTURE_CUT = 14.0           # mean change (0-255) between two sampled frames of the pack that is a cut
PANEL_FILL_ASPECT = 1.35     # a wider content box is shown whole, a narrower one fills the panel


def _cover_lines(width: int, height: int) -> List[str]:
    # Without the camera (a cutscene, a loading screen) the picture fills the frame: a full-height crop of
    # its middle, where games put what matters. A letterboxed strip would shrink it to a third of the screen.
    cover_w = clamp_even(int(round(height * CANVAS_W / CANVAS_H)), 2, width)
    return [
        f"[gm_fit]crop={cover_w}:{height}:{clamp_even((width - cover_w) // 2, 0, width - cover_w)}:0,"
        f"scale={CANVAS_W}:{CANVAS_H}:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1[gm_alt]"
    ]


def _foregrounds(report, width, height, duration):
    parts = report.get("segments", [report])
    bounds = {0.0, duration}
    for part in parts:
        for a, b in part.get("between", []):
            bounds.update((a, b))
    for a, b in report.get("fallback_ranges", []):
        bounds.update((a, b))
    if report.get("split"):
        for a, b in report["split"]["between"]:
            bounds.update((a, b))
    intervals = sorted(t for t in bounds if 0 <= t <= duration)
    shots = []
    for start, end in zip(intervals, intervals[1:]):
        mid = (start + end) / 2
        part = next((p for p in parts if any(a <= mid < b for a, b in p.get("between", [(0, duration)]))), report)
        if any(a <= mid < b for a, b in report.get("fallback_ranges", [])):
            cw = clamp_even(round(height * CANVAS_W / CANVAS_H), 2, width)
            row = foreground(start, end, "cover", "camera_absent", CANVAS_H,
                             [clamp_even((width - cw) // 2, 0, width - cw), 0, cw, height])
        elif report.get("split") and any(a <= mid < b for a, b in report["split"]["between"]):
            row = foreground(start, end, "pair", "game_comparison", CANVAS_H)
            row["panels"] = [report["split"]["left"], report["split"]["right"]]
        else:
            row = foreground(start, end, "gaming", "gameplay", part.get("foreground_height", CANVAS_H), part["gameplay"])
            row["gameplay_panel"] = part["gameplay_panel"]
            if part.get("facecam_panel"):
                row["facecam_panel"] = part["facecam_panel"]
                row["facecam"] = part.get("facecam")
        shots.append(row)
    return shots


def build_gaming_layout(profile: GamingProfile, duration: float) -> Dict[str, Any]:
    """The filter graph and report for a clip classified as gameplay.

    One self-contained ``filter_complex`` ending in ``[vout]`` (1080x1920): the
    camera panel, the gameplay crop with HUD cut-outs overlaid, and, for spans
    where the stream shows something else, a full-height crop of the middle of the frame.
    """
    fallbacks = [(a, b) for a, b in profile.fallback_ranges if b > a]
    # The last span runs to the final frame even when the stream is a little longer than probed.
    fallbacks = [(a, 1e6 if b >= duration - 0.05 else b) for a, b in fallbacks]
    part = _compose(profile, "gm", "[gm_out]" if fallbacks else "[vout]")

    labels = part["inputs"] + (["gm_bg", "gm_fit"] if fallbacks else [])
    graph = [f"[0:v]split={len(labels)}" + "".join(f"[{name}]" for name in labels)] + part["lines"]
    if fallbacks:
        graph.append("[gm_bg]nullsink")
        graph.extend(_cover_lines(profile.width, profile.height))
        graph.append(f"[gm_out][gm_alt]overlay=0:0:enable='{_between(fallbacks)}'[vout]")

    report = dict(part["report"])
    crosshair = report.pop("crosshair")
    report["fallback_ranges"] = [[round(a, 3), round(min(b, duration), 3)] for a, b in fallbacks]
    report["crosshair"] = crosshair
    return {
        "kind": "gaming",
        "video_filter": ";".join(graph),
        "mode": "complex",
        "caption_y": choose_caption_y(part["occupied"], part["panel_y"], part["panel_h"]),
        # The hook title sits on the seam under the camera; without a camera it keeps its usual place.
        "hook_center_y": (part["cam_h"] / CANVAS_H) if part["cam_h"] else None,
        "foregrounds": _foregrounds(report, profile.width, profile.height, duration),
        "gaming": report,
        "camera_boxes": camera_boxes([profile]),
    }


def build_picture_layout(profile: GamingProfile, duration: float) -> Dict[str, Any]:
    """A portrait picture between black bars, shown whole: the bars are cut off and the picture takes the canvas
    width (or its height, for one taller than 9:16), centred on black. Nothing inside it is moved, so the stream's
    own camera is shown once and its game as large as the streamer made it."""
    picture = profile.picture
    target = CANVAS_W / CANVAS_H
    aspect = picture.w / picture.h
    crop = picture
    if abs(aspect / target - 1) <= PICTURE_COVER_TOLERANCE:
        # Close enough to 9:16 to fill the canvas: the few rows or columns too many come off both ends.
        if aspect > target:
            cw = clamp_even(int(round(picture.h * target)), 2, picture.w)
            cx = clamp_even(picture.x + (picture.w - cw) // 2, picture.x, picture.x2 - cw)
            crop = Rect(cx, picture.y, cw, picture.h)
        else:
            ch = clamp_even(int(round(picture.w / target)), 2, picture.h)
            cy = clamp_even(picture.y + (picture.h - ch) // 2, picture.y, picture.y2 - ch)
            crop = Rect(picture.x, cy, picture.w, ch)
        out_w, out_h = CANVAS_W, CANVAS_H
    else:
        scale = min(CANVAS_W / picture.w, CANVAS_H / picture.h)
        out_w = clamp_even(int(round(picture.w * scale)), 2, CANVAS_W)
        out_h = clamp_even(int(round(picture.h * scale)), 2, CANVAS_H)
    x = clamp_even((CANVAS_W - out_w) // 2, 0, CANVAS_W - out_w)
    y = clamp_even((CANVAS_H - out_h) // 2, 0, CANVAS_H - out_h)
    sharpen = f",{UPSCALE_SHARPEN_FILTER}" if crop.w < out_w else ""
    chain = f"crop={crop.w}:{crop.h}:{crop.x}:{crop.y},scale={out_w}:{out_h}:flags=lanczos{sharpen},setsar=1"
    if (out_w, out_h) != (CANVAS_W, CANVAS_H):
        chain += f",pad={CANVAS_W}:{CANVAS_H}:{x}:{y}:black"

    def on_canvas(r: Rect) -> Tuple[float, float, float, float]:
        kx, ky = out_w / crop.w, out_h / crop.h
        return (x + (r.x - crop.x) * kx, y + (r.y - crop.y) * ky, r.w * kx, r.h * ky)

    # Under the stream's camera the picture is the game: the hook title ends on that seam and captions stay below it.
    seam, hook = None, None
    cam = profile.facecam
    if cam is not None:
        across_top = (cam.w >= PICTURE_CAMERA_MIN_WIDTH * picture.w and cam.h <= PICTURE_CAMERA_MAX_HEIGHT * picture.h
                      and cam.y - picture.y <= PICTURE_CAMERA_TOP * picture.h)
        if across_top:
            seam = int(round(on_canvas(cam)[1] + on_canvas(cam)[3]))
            hook = seam / CANVAS_H - PICTURE_HOOK_ABOVE_SEAM
        elif profile.face is not None:
            # A camera whose lower edge was not found: under the chin, wherever the camera ends.
            fx, fy, fw, fh = profile.face
            chin = on_canvas(Rect(int(fx), int(fy), max(1, int(fw)), max(1, int(fh))))
            hook = (chin[1] + chin[3]) / CANVAS_H + PICTURE_HOOK_BELOW_FACE
        if hook is not None and not 0.08 <= hook <= 0.6:
            hook = None
    panel_y = seam if seam is not None else y
    panel_h = max(2, y + out_h - panel_y)
    report = {
        "facecam": None, "facecam_panel": None,
        "gameplay": crop.as_list(),
        "gameplay_panel": [x, y, out_w, out_h],
        "foreground_height": out_h,
        "hud": [],
        "fallback_ranges": [],
        "crosshair": profile.crosshair,
        "picture": picture.as_list(),
    }
    return {
        "kind": "gaming",
        "video_filter": f"[0:v]{chain}[vout]",
        "mode": "complex",
        "caption_y": choose_caption_y([on_canvas(r) for r in profile.hud], panel_y, panel_h),
        "hook_center_y": hook,
        "foregrounds": _foregrounds(report, profile.width, profile.height, duration),
        "gaming": report,
        "camera_boxes": camera_boxes([profile]),
    }


def camera_boxes(profiles: Sequence[GamingProfile]) -> List[List[float]]:
    """Every camera rectangle as (x0, y0, x1, y1) fractions of the source frame: what source-caption
    masking must never paint over (``source_captions.mask_boxes``)."""
    boxes = []
    for profile in profiles:
        cam = profile.facecam
        if cam is None or profile.width <= 0 or profile.height <= 0:
            continue
        boxes.append([round(cam.x / profile.width, 4), round(cam.y / profile.height, 4),
                      round(cam.x2 / profile.width, 4), round(cam.y2 / profile.height, 4)])
    return boxes


def _split_panes(frames: np.ndarray, profile: GamingProfile) -> List[Rect]:
    from .call_split import chrome_bounds

    if len(frames) < 2:
        return []
    gray = np.stack([cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                     for frame in frames[::max(1, len(frames) // 12)]])
    _, h, w = gray.shape
    panes = []
    for left, right in ((0, w // 2), (w // 2, w)):
        x, y, pw, ph = chrome_bounds(gray[:, :, left:right])
        sx, sy = profile.width / w, profile.height / h
        panes.append(Rect(round((left + x) * sx), round(y * sy), round(pw * sx), round(ph * sy)))
    return panes


def build_split_layout(profile: GamingProfile, duration: float) -> Dict[str, Any]:
    """A side-by-side comparison: the left picture over the right one while the screen is split, and the
    full-height middle of the picture in between."""
    width, height = profile.width, profile.height
    gap = clamp_even(int(round(width * SPLIT_GAP)), 2, width // 8)
    panes = profile.split_panes or [Rect(0, 0, width // 2, height), Rect(width // 2, 0, width - width // 2, height)]
    crops = []
    for index, pane in enumerate(panes):
        x0 = max(pane.x, width // 2 + gap if index else 0)
        x1 = min(pane.x2, width if index else width // 2 - gap)
        cw = clamp_even(int(min(x1 - x0, pane.h * CANVAS_W / SPLIT_PANEL_H)), 2, width)
        ch = clamp_even(round(cw * SPLIT_PANEL_H / CANVAS_W), 2, pane.h)
        x = clamp_even((x0 + x1 - cw) // 2, x0, x1 - cw)
        y = clamp_even(int(pane.y + (pane.h - ch) * SPLIT_CROP_DOWN), pane.y, pane.y2 - ch)
        crops.append(Rect(x, y, cw, ch))
    left, right = crops
    spans = [(a, 1e6 if b >= duration - 0.05 else b) for a, b in profile.split_ranges if b > a]
    graph = ["[0:v]split=3[gm_fit][sp_l][sp_r]"] + _cover_lines(width, height)
    for tag, r, name in (("sp_l", left, "sp_top"), ("sp_r", right, "sp_bottom")):
        graph.append(
            f"[{tag}]crop={r.w}:{r.h}:{r.x}:{r.y},scale={CANVAS_W}:{SPLIT_PANEL_H}:flags=lanczos,"
            f"{UPSCALE_SHARPEN_FILTER},setsar=1[{name}]"
        )
    graph.append("[sp_top][sp_bottom]vstack=inputs=2[sp_out]")
    graph.append(f"[gm_alt][sp_out]overlay=0:0:enable='{_between(spans)}'[vout]")
    cover_w = clamp_even(int(round(height * CANVAS_W / CANVAS_H)), 2, width)
    report = {
        "facecam": None, "facecam_panel": None,
        "gameplay": [clamp_even((width - cover_w) // 2, 0, width - cover_w), 0, cover_w, round_to_even(height)],
        "gameplay_panel": [0, 0, CANVAS_W, CANVAS_H],
        "hud": [],
        "fallback_ranges": [],
        "crosshair": False,
        "split": {"left": left.as_list(), "right": right.as_list(),
                  "between": [[round(a, 3), round(min(b, duration), 3)] for a, b in spans]},
    }
    return {
        "kind": "gaming",
        "video_filter": ";".join(graph),
        "mode": "complex",
        "caption_y": CAPTION_CANDIDATES[0],
        "hook_center_y": None,
        "foregrounds": _foregrounds(report, width, height, duration),
        "gaming": report,
    }


def build_camera_layouts(profiles: Sequence[GamingProfile], duration: float) -> Dict[str, Any]:
    """The filter graph for a clip in which several cameras take turns (``profile.active`` says when).

    The full-frame crop is the base; each camera's layout is laid over it for the seconds that camera is on
    screen. Captions and the hook title keep one place for the whole clip: the one the longest camera needs.
    """
    width, height = profiles[0].width, profiles[0].height
    parts = []
    for n, profile in enumerate(profiles):
        shown = _minus(profile.active, profile.fallback_ranges)
        if shown:
            parts.append((profile, shown, _compose(profile, f"g{n}", f"[g{n}_out]"), f"[g{n}_out]"))
    labels = [name for _, _, part, _ in parts for name in part["inputs"]] + ["gm_fit"]
    graph = [f"[0:v]split={len(labels)}" + "".join(f"[{name}]" for name in labels)]
    for _, _, part, _ in parts:
        graph.extend(part["lines"])
    graph.extend(_cover_lines(width, height))
    previous = "[gm_alt]"
    for n, (_, shown, _, out) in enumerate(parts):
        enable = _between([(a, 1e6 if b >= duration - 0.05 else b) for a, b in shown])
        target = "[vout]" if n == len(parts) - 1 else f"[gm_m{n}]"
        graph.append(f"{previous}{out}overlay=0:0:enable='{enable}'{target}")
        previous = target

    def seconds(item) -> float:
        return sum(b - a for a, b in item[1])

    lead = max(parts, key=seconds)[2]
    segments = [
        {**part["report"], "between": [[round(a, 3), round(min(b, duration), 3)] for a, b in shown]}
        for _, shown, part, _ in parts
    ]
    everything = [(a, b) for _, shown, _, _ in parts for a, b in shown]
    report = dict(lead["report"])
    report["fallback_ranges"] = [[round(a, 3), round(b, 3)] for a, b in _minus([(0.0, duration)], everything)]
    report["segments"] = segments
    # One caption row for the clip: the candidate that crosses the least HUD over all cameras, by time on screen.
    panel_y = max(part["panel_y"] for _, _, part, _ in parts)
    best, best_cost = CAPTION_CANDIDATES[0], None
    for candidate in CAPTION_CANDIDATES:
        band = (CANVAS_W * 0.1, (candidate - CAPTION_BAND / 2) * CANVAS_H, CANVAS_W * 0.8, CAPTION_BAND * CANVAS_H)
        if band[1] < panel_y:
            continue
        cost = 0.0
        for item in parts:
            part = item[2]
            centre_zone = (CANVAS_W * 0.3, part["panel_y"] + part["panel_h"] * 0.44, CANVAS_W * 0.4, part["panel_h"] * 0.12)
            cost += seconds(item) * sum(_overlap(band, rect) for rect in list(part["occupied"]) + [centre_zone])
        if best_cost is None or cost < best_cost - 1e-6:
            best, best_cost = candidate, cost
        if cost == 0:
            break
    return {
        "kind": "gaming",
        "video_filter": ";".join(graph),
        "mode": "complex",
        "caption_y": best,
        "hook_center_y": (lead["cam_h"] / CANVAS_H) if lead["cam_h"] else None,
        "foregrounds": _foregrounds(report, profiles[0].width, profiles[0].height, duration),
        "gaming": report,
        "camera_boxes": camera_boxes([profile for profile, _shown, _part, _out in parts]),
    }


def gaming_shot(
    path: Path,
    width: int,
    height: int,
    start: float,
    end: float,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> Optional[Dict[str, Any]]:
    """Classify one insert on its own clock after the clip-wide detector declined."""
    duration = end - start
    if duration * SEGMENT_MAX_SAMPLE_FPS < MIN_SAMPLES:
        return None
    slice_kw: Dict[str, Any] = {}
    if keep_ranges and len(keep_ranges) >= 2:
        slice_kw["keep_ranges"] = keep_ranges
        if output_offsets is not None:
            slice_kw["output_offsets"] = output_offsets
    elif clip_duration is not None:
        slice_kw["clip_start"] = clip_start
        slice_kw["clip_duration"] = clip_duration
    times, frames = sample_clip_frames(path, width, height, duration, start=start, **slice_kw)
    if len(frames) < MIN_SAMPLES:
        return None
    evidence = measure_frames(frames, times)
    if detect_faces is _DEFAULT_DETECT_FACES and _can_skip_face_detection(evidence, duration):
        return None
    profile = classify_gaming(evidence, detect_faces(frames), width, height, duration)
    if not profile.is_gaming or not _camera_confirmed(profile, frames, times):
        return None
    if profile.split_ranges:
        profile.split_panes = _split_panes(frames, profile)
        return build_split_layout(profile, duration)
    return build_gaming_layout(profile, duration)


PANEL_WHOLE = 0.8            # a content box larger than this is the whole screen
DARK_LIT = 42.0              # grey level that a quarter of the picture reaches at least
DARK_MOST = 1.7
DARK_GROUND = 0.08           # what counts as black at most
DARK_WHITE = 0.45            # a lamp or a line of the display: no less than this becomes white
DARK_COLOUR = 1.5


def _camera_confirmed(profile: GamingProfile, frames: Sequence[np.ndarray], times: Sequence[float]) -> bool:
    """Whether a face over a calm picture is a camera beside a screen, asked of the vision model (``AIM_FRAMING``).

    Somebody small on a wide stage measures the same as a streamer beside a board: one still picture, one little face."""
    from .fleece import model_key

    if profile.facecam is None or profile.crosshair or profile.hud or not fx_env.aim_enabled() or not model_key():
        return True
    try:
        from .aim import screen

        seen = screen(frames, times, key=model_key(), model=fx_env.aim_model())
    except Exception as exc:  # noqa: BLE001 - without an answer the shot keeps its plain framing
        logger.warning("aim_shot_failed error=%s", type(exc).__name__)
        return False
    if any(on for _, on in seen.shown):
        profile.game = seen.game
        return True
    logger.info("Game insert dropped: no camera beside a screen, but %s", seen.what)
    return False


def picture_cuts(path: Path, duration: float, slice_kw: Dict[str, Any]) -> List[float]:
    """The hard cuts of a clip, from its shared frames."""
    from .exact_cuts import hard_cuts_near
    from .frame_pack import get_clip_frame_pack

    pack = get_clip_frame_pack(path, **slice_kw)
    if pack is None or pack.count < 2:
        return []
    small = pack.frames[:, ::8, ::8].astype(np.int16)
    change = np.abs(np.diff(small, axis=0)).mean(axis=(1, 2, 3))
    cuts = [(i + 1) / pack.fps for i in np.nonzero(change > PICTURE_CUT)[0]]
    return [cut[0] for cut in hard_cuts_near(path, cuts, duration, **slice_kw)] or cuts if cuts else []


def dark_lift(luma: np.ndarray) -> Tuple[float, Tuple[float, float]]:
    """``(gamma, (black, white))`` that make a game in the dark visible, from its grey frames; gamma 1 for any other."""
    lit = float(np.percentile(luma, 75))
    if lit >= DARK_LIT:
        return 1.0, (0.0, 1.0)
    black, white = (float(level) / 255 for level in np.percentile(luma, (10, 99.5)))
    black, white = round(min(black, DARK_GROUND), 3), round(max(white, DARK_WHITE), 3)
    gamma = math.log(max((lit / 255 - black) / (white - black), 0.004)) / math.log(DARK_LIT / 255)
    return round(min(DARK_MOST, max(gamma, 1.01)), 2), (black, white)


def _in_the_dark(gamma: float, black: float, white: float) -> str:
    light = f"clip(((val-minval)/(maxval-minval)-{black:g})/{white - black:g},0,1)"
    colour = f"clip(128+(val-128)*{DARK_COLOUR:g},minval,maxval)"
    return f",lutyuv=y='minval+(maxval-minval)*pow({light},{1 / gamma:.4f})':u='{colour}':v='{colour}'"


def _lighten(profiles: Sequence[GamingProfile], frames: np.ndarray) -> None:
    """A game in the dark gets lighter below the player's camera, which is lit and does not count."""
    small = frames[:, ::8, ::8].astype(np.float32).mean(axis=3)
    for profile in profiles:
        seen = np.ones(small.shape[1:], bool)
        if profile.facecam:
            across, down = small.shape[2] / profile.width, small.shape[1] / profile.height
            box = profile.facecam
            seen[int(box.y * down):math.ceil(box.y2 * down), int(box.x * across):math.ceil(box.x2 * across)] = False
        if seen.any():
            profile.lift, profile.ground = dark_lift(small[:, seen])


def _panel_focus(box: Tuple[float, float, float, float], width: int, height: int) -> Tuple[Rect, bool]:
    x, y = int(box[0] * width), int(box[1] * height)
    focus = Rect(x, y, int(box[2] * width) - x, int(box[3] * height) - y)
    return focus, focus.w <= PANEL_FILL_ASPECT * focus.h


CALLERS = 2                  # tiles with a face at the same moment
CALL_LOOKS = 10
CALL_SHARE = 0.6             # of the looks


def _callers(tiles: Sequence[Tuple[float, float, float, float]], frames: np.ndarray) -> bool:
    """Whether these are people side by side for most of the clip. One speaker alone, who joined everybody else for the last
    second, was once shown twice: as a piece of their own face, and whole below it."""
    if any(min(b[2], d[2]) - max(b[0], d[0]) > 0.02 and min(b[3], d[3]) - max(b[1], d[1]) > 0.02
           for i, b in enumerate(tiles) for d in tiles[i + 1:]):
        return False
    height, width = frames[0].shape[:2]
    looks = frames[np.linspace(0, len(frames) - 1, min(CALL_LOOKS, len(frames))).round().astype(int)]
    together = 0
    for there in detect_faces(looks):
        shown = {i for x, y, w, h in (face[:4] for face in there) for i, (x0, y0, x1, y1) in enumerate(tiles)
                 if x0 <= (x + w / 2) / width <= x1 and y0 <= (y + h / 2) / height <= y1 and w / width <= x1 - x0}
        together += len(shown) >= CALLERS
    if together < CALL_SHARE * len(looks):
        logger.info("No call: people side by side in %d of %d looks", together, len(looks))
        return False
    return True


_NO_GAME: "OrderedDict[str, bool]" = OrderedDict()


def _clip_name(path: Path, slice_kw: Mapping[str, Any]) -> str:
    return f"{path}|{sorted((key, str(value)) for key, value in slice_kw.items())}"


def _remember_no_game(path: Path, slice_kw: Mapping[str, Any], none: bool) -> None:
    _NO_GAME[_clip_name(path, slice_kw)] = none
    while len(_NO_GAME) > 64:
        _NO_GAME.popitem(last=False)


def not_a_game(path: Path, slice_kw: Mapping[str, Any]) -> bool:
    """Whether the look at the whole clip (``_seen_screen``) found no video game in it."""
    return _NO_GAME.get(_clip_name(path, slice_kw), False)


OTHER_CAMERA = 0.35          # share of the smaller box both cameras have in common: below it they are two places
CAMERA_SNAP = (0.03, 0.10)   # how far a side of the camera a model saw moves to the line it meant (across, down)
CAMERA_MOMENTS = (50, 70)    # percentiles over the moments at which a line counts: always there, there for a third of the clip
CAMERA_AGAIN = 1.0           # a camera back for less than this many seconds is not shown again
CAMERA_STEP = 10.0           # grey levels between a camera's edge and the game beside it
CAMERA_BORDER = 0.45         # share of the border with such a step while the camera is there; less cannot be measured
CAMERA_CLEAR = 0.8           # ... and where only the measurement speaks
CAMERA_AWAY = 1.0            # seconds it is gone at least then
CAMERA_THERE = 0.65          # ... and the part of that share below which it is gone
CAMERA_SIDE = 0.35           # share of a side's usual strength at which it still is one
CAMERA_LEAST = 0.35          # ... over at least this share of the height the model gave
CAMERA_SHAPE = (0.5, 2.8)    # width by height of a camera picture
CAMERA_LINE = 2.5            # ... and how much stronger than its surroundings that line is


def _other_camera(profile: GamingProfile, camera: Rect) -> bool:
    """Whether the camera a model saw is somewhere else than the measured one: a portrait in the game's own display was
    taken for the player."""
    if profile.facecam is None:
        return True
    mine = profile.facecam
    over = max(0, min(camera.x2, mine.x2) - max(camera.x, mine.x)) * max(0, min(camera.y2, mine.y2) - max(camera.y, mine.y))
    return over < OTHER_CAMERA * min(camera.w * camera.h, mine.w * mine.h)


def _on_its_edges(box: Tuple[float, float, float, float], frames: Sequence[np.ndarray]) -> Tuple[float, float, float, float]:
    """``box`` (0 to 1) with its sides on the lines that stand still through the clip. A model reads a side to a few hundredths,
    and what is too much shows the game's own display under the player."""
    if len(frames) < 3:
        return box
    grey = np.stack([frame.astype(np.float32).mean(axis=2) for frame in frames[::max(1, len(frames) // 24)]])

    def drawn(found: Tuple[float, float, float, float]) -> float:
        lined = _border(found, grey)
        return -1.0 if lined is None else float(np.percentile(lined, max(CAMERA_MOMENTS)))

    return max((_edges(box, grey, moments) for moments in CAMERA_MOMENTS), key=drawn)


def _edges(box: Tuple[float, float, float, float], grey: np.ndarray, moments: int) -> Tuple[float, float, float, float]:
    h, w = grey.shape[1:]
    x0, y0, x1, y1 = (int(round(box[0] * w)), int(round(box[1] * h)), int(round(box[2] * w)), int(round(box[3] * h)))

    def snapped(at: int, along: np.ndarray, reach: int, size: int) -> int:
        if at <= 2 or at >= size - 2:
            return at
        low, high = max(1, at - reach), min(len(along), at + reach + 1)
        best = low + int(along[low:high].argmax())
        return best if along[best] >= CAMERA_LINE * max(float(np.median(along[low:high])), 1.0) else at

    inner_x, inner_y = max(1, (x1 - x0) // 6), max(1, (y1 - y0) // 6)
    rows = grey[:, y0 + inner_y:max(y0 + inner_y + 1, y1 - inner_y), :]
    columns = grey[:, :, x0 + inner_x:max(x0 + inner_x + 1, x1 - inner_x)]
    # The step between neighbours. The camera may be gone for more than half of the clip.
    across = np.percentile(np.abs(np.diff(rows, axis=2)).mean(axis=1), moments, axis=0)
    down = np.percentile(np.abs(np.diff(columns, axis=1)).mean(axis=2), moments, axis=0)
    reach_x, reach_y = max(1, round(CAMERA_SNAP[0] * w)), max(1, round(CAMERA_SNAP[1] * h))
    x0, x1 = (snapped(at - 1, across, reach_x, w) + 1 for at in (x0, x1))
    y0, y1 = (snapped(at - 1, down, reach_y, h) + 1 for at in (y0, y1))
    # Names, health and ammunition below the camera are easily read as part of it. Its sides are lines from its top to its
    # bottom and no further.
    top, bottom = max(0, y0 - reach_y // 3), min(h, y1 + reach_y // 3)
    if 2 < x0 < x1 < w - 2 and bottom - top >= 6:
        beside = [np.percentile(np.abs(grey[:, top:bottom, at] - grey[:, top:bottom, at - 1]), moments, axis=0) for at in
                  (x0 - 1, x0, x0 + 1, x1 - 1, x1, x1 + 1)]
        side = np.minimum(np.maximum.reduce(beside[:3]), np.maximum.reduce(beside[3:]))
        lined = np.convolve(side, np.ones(3) / 3, "same") >= max(CAMERA_SIDE * float(np.percentile(side, 85)), 3.0)
        runs, start = [], None
        for at, on in enumerate([*lined, False]):
            if on and start is None:
                start = at
            elif not on and start is not None:
                if runs and start - runs[-1][1] <= max(2, round(0.02 * h)):
                    runs[-1] = (runs[-1][0], at)
                else:
                    runs.append((start, at))
                start = None
        a, b = max(runs, key=lambda run: run[1] - run[0], default=(0, 0))
        if b - a >= CAMERA_LEAST * (y1 - y0) and CAMERA_SHAPE[0] <= (x1 - x0) / (b - a) <= CAMERA_SHAPE[1]:
            near = max(2, round(0.012 * h))
            y0, y1 = (at if at <= 2 or at >= h - 2 else snapped(at - 1, down, near, h) + 1 for at in (top + a, top + b))
    return (x0 / w, y0 / h, x1 / w, y1 / h) if x1 - x0 >= 0.03 * w and y1 - y0 >= 0.03 * h else box


def _border(box: Tuple[float, float, float, float], grey: np.ndarray) -> Optional[np.ndarray]:
    """For every moment of ``grey`` the share of the border of ``box`` that is a step in the picture."""
    h, w = grey.shape[1:]
    x0, y0, x1, y1 = (int(round(v * size)) for v, size in zip(box, (w, h, w, h)))
    sides = []
    for at, low, high, size, turned in ((x0, y0, y1, w, False), (x1, y0, y1, w, False), (y0, x0, x1, h, True), (y1, x0, x1, h, True)):
        if at <= 2 or at >= size - 2 or high - low < 6:
            continue            # the edge of the screen says nothing
        picture = grey.transpose(0, 2, 1) if turned else grey
        steps = [np.abs(picture[:, low + 1:high - 1, i] - picture[:, low + 1:high - 1, i - 1]) for i in (at - 1, at, at + 1)]
        sides.append((np.maximum.reduce(steps) >= CAMERA_STEP).mean(axis=1))
    return np.mean(sides, axis=0) if len(sides) >= 2 else None


def _camera_gone(box: Tuple[float, float, float, float], frames: np.ndarray, times: Sequence[float],
                 shown: Optional[Sequence[Tuple[float, bool]]], duration: float) -> List[Tuple[float, float]]:
    """The seconds in which the picture at ``box`` has no camera borders: a broadcast takes the player off the screen in the
    middle of a shot, when a round is won, or has not put it there yet. Without a model's ``shown`` only a border that is
    clear while the camera is there says so."""
    lined = _border(box, np.asarray(frames, np.float32).mean(axis=3))
    if shown is None:
        if lined is None or (usual := float(np.percentile(lined, 75))) < CAMERA_CLEAR:
            return []
        return [(a, b) for a, b in fallback_ranges(lined >= CAMERA_THERE * usual, times, duration) if b - a >= CAMERA_AWAY]
    seen = [int(np.argmin(np.abs(np.asarray(times) - at))) for at, on in shown if on]
    if lined is None or not seen or (usual := float(np.median(lined[seen]))) < CAMERA_BORDER:
        return []               # a camera without borders that can be measured
    return fallback_ranges(lined >= CAMERA_THERE * usual, times, duration)


def _joined(*spans: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
    out: List[Tuple[float, float]] = []
    for start, end in sorted(span for group in spans for span in group):
        if out and start <= out[-1][1] + CAMERA_AGAIN:
            out[-1] = (out[-1][0], max(end, out[-1][1]))
        else:
            out.append((start, end))
    return out


def _without_absent_cameras(profiles: Sequence[GamingProfile], path: Path, duration: float, slice_kw: Dict[str, Any]) -> None:
    """Leaves the camera's layout where a measured camera is not on the screen: before a broadcast puts it there, after a
    round. Its place shows the game or a name then."""
    asked = [p for p in profiles if p.is_gaming and p.game and p.facecam is not None and not p.virtual_camera
             and p.picture is None and not p.split_ranges and not p.active]
    if not asked or not fx_env.aim_enabled():
        return
    try:
        from .frame_pack import get_clip_frame_pack

        pack = get_clip_frame_pack(path, **slice_kw)
        if pack is None or pack.count < 6:
            return
        times = [(i + 0.5) / pack.fps for i in range(pack.count)]
        for p in asked:
            cam = p.facecam
            box = (cam.x / p.width, cam.y / p.height, cam.x2 / p.width, cam.y2 / p.height)
            present = [pack.frames[i] for i, t in enumerate(times) if not any(a <= t <= b for a, b in p.fallback_ranges)]
            gone = _camera_gone(_on_its_edges(box, present or list(pack.frames)), pack.frames, times, None, duration)
            if gone and sum(b - a for a, b in gone) < duration:
                p.fallback_ranges = _joined(p.fallback_ranges, gone)
                logger.info("Gaming camera not there: %s", [(round(a, 1), round(b, 1)) for a, b in p.fallback_ranges])
    except Exception as exc:  # noqa: BLE001 - the layout stands as it is
        logger.warning("camera_presence_failed error=%s", type(exc).__name__, exc_info=True)


def _seen_screen(profiles: Sequence[GamingProfile], path: Path, width: int, height: int, duration: float,
                 slice_kw: Dict[str, Any]) -> List[GamingProfile]:
    """The profiles with a vision model's look at the screen (``media.aim``, switch ``AIM_FRAMING``).

    A board, a page or a table off the middle gets the panel; a game with a crosshair or a follow camera keeps its
    middle. A screen recording with a camera that nothing else recognised (a chess board that fills one half) gets a
    profile of its own. On any failure everything stays as it was."""
    from .fleece import model_key

    gaming = [p for p in profiles if p.is_gaming]
    open_ = [p for p in gaming if not p.crosshair and p.picture is None and not p.split_ranges
             and (p.reason == "facecam_still" or p.focus is None or not p.focus_fill)]
    # A shooter without a camera of its own edges: the face may be a character's portrait beside the ammunition.
    doubted = [p for p in gaming if p.game and p.picture is None and not p.split_ranges and (p.facecam is None or p.virtual_camera)]
    if (gaming and not open_ and not doubted) or not fx_env.aim_enabled() or not model_key():
        return gaming
    try:
        from .aim import away, listeners, screen, talking, turns
        from .frame_pack import get_clip_frame_pack

        pack = get_clip_frame_pack(path, **slice_kw)
        if pack is None or not pack.count:
            return gaming
        times = [(i + 0.5) / pack.fps for i in range(pack.count)]
        gone = [span for p in open_ for span in p.fallback_ranges]
        kept = [i for i, t in enumerate(times) if not any(a <= t <= b for a, b in gone)] or list(range(pack.count))
        seen = screen([pack.frames[i] for i in kept], [times[i] for i in kept], key=model_key(), model=fx_env.aim_model())
        _remember_no_game(path, slice_kw, not seen.game)

        def inside(box: Tuple[float, float, float, float]) -> Rect:
            inset = 0.006       # the edge of the box is read to a few pixels: rather lose one than show the frame around it
            x0, y0, x1, y1 = box
            return Rect(round_to_even(int((x0 + inset) * width)), round_to_even(int((y0 + inset) * height)),
                        round_to_even(int((x1 - x0 - 2 * inset) * width)), round_to_even(int((y1 - y0 - 2 * inset) * height)))

        called = bool(seen.tiles) and _callers(seen.tiles, pack.frames)
        said = turns(talking(seen, pack.frames, times), duration) if called else []
        if said:
            # A call with several callers: whoever talks large on top, and below whoever they talk to.
            below = listeners(seen, pack.frames, times, said)
            logger.info("Call: %s", [(who + 1, round(a, 1), round(b, 1)) for who, a, b in said])
            found = []
            for who in dict.fromkeys(tile for tile, _, _ in said):
                found.append(GamingProfile(
                    width=width, height=height, is_gaming=True, reason="call", game=False, facecam=inside(seen.tiles[who]), focus=inside(seen.tiles[below[who]]),
                    active=[(a, b) for tile, a, b in said if tile == who] if len({t for t, _, _ in said}) > 1 else []))
                logger.info("Gaming analysis: %s", found[-1].summary())
            return found
        if gaming and seen.game and seen.camera and all(_other_camera(p, inside(seen.camera)) for p in gaming):
            box = _on_its_edges(seen.camera, [pack.frames[i] for i in kept])
            camera = inside(box)
            if camera.w >= 40 and camera.h >= 40:
                if len(kept) < pack.count:
                    # What was left out had not the wrong camera; whether it has the right one is not known yet.
                    seen = screen(pack.frames, times, key=model_key(), model=fx_env.aim_model())
                found = GamingProfile(width=width, height=height, is_gaming=True, reason="game_with_camera", facecam=camera,
                                      crosshair=any(p.crosshair for p in gaming),
                                      fallback_ranges=_joined(away(seen.shown, picture_cuts(path, duration, slice_kw), duration),
                                                              _camera_gone(box, pack.frames, times, seen.shown, duration)))
                _lighten([found], pack.frames)
                logger.info("Gaming analysis: another camera than measured: %s", found.summary())
                return [found]
        if gaming and not open_:
            return gaming
        if gaming:
            if not any(on for _, on in seen.shown) and all(p.reason == "facecam_still" for p in gaming):
                logger.info("Gaming layout dropped: no camera beside a screen, but %s", seen.what)
                return []       # a grid of callers, a still room with a picture on the wall
            if seen.filmed and all(p.facecam is not None for p in gaming):
                logger.info("Gaming layout dropped: nothing but a filmed scene, %s", seen.what)
                return []       # a corner of the street that stood still, or a face in the audience
            for p in open_:
                p.game = seen.game
                p.commented = seen.commented and p.facecam is not None and not _other_camera(p, inside(seen.camera))
            if seen.game:
                _lighten(open_, pack.frames)
            for p in open_ if seen.content else ():
                p.focus, p.focus_fill = _panel_focus(seen.content, p.width, p.height)
            return gaming
        if not seen.camera:
            return gaming
        camera = inside(seen.camera)
        whole = not seen.content or min(seen.content[2] - seen.content[0], seen.content[3] - seen.content[1]) > PANEL_WHOLE
        if seen.game and whole and camera.w >= 40 and camera.h >= 40:
            # A game too dark or too calm to be measured as one, with the player's camera over it.
            found = GamingProfile(width=width, height=height, is_gaming=True, reason="game_with_camera", facecam=camera,
                                  fallback_ranges=away(seen.shown, picture_cuts(path, duration, slice_kw), duration))
            _lighten([found], pack.frames)
            logger.info("Gaming analysis: %s", found.summary())
            return [found]
        if not seen.content:
            return gaming
        focus, fill = _panel_focus(seen.content, width, height)
        over = max(0, min(camera.x2, focus.x2) - max(camera.x, focus.x)) * max(0, min(camera.y2, focus.y2) - max(camera.y, focus.y))
        if camera.w < 40 or camera.h < 40 or over > 0.6 * camera.w * camera.h and not fill:
            return gaming
        found = GamingProfile(width=width, height=height, is_gaming=True, reason="screen_with_camera", game=False, facecam=camera,
                              focus=focus, focus_fill=fill,
                              fallback_ranges=away(seen.shown, picture_cuts(path, duration, slice_kw), duration))
        logger.info("Gaming analysis: %s", found.summary())
        return [found]
    except Exception as exc:  # noqa: BLE001 - the layouts stand as they are
        logger.warning("aim_panel_failed error=%s", type(exc).__name__, exc_info=True)
        return gaming


def choose_gaming_layout(
    path: Path,
    width: int,
    height: int,
    duration: float,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[Sequence[Tuple[float, float]]] = None,
    output_offsets: Optional[Sequence[float]] = None,
) -> Optional[Dict[str, Any]]:
    """The gaming layout for this clip, or None to keep the regular layouts.

    None when the switch is off, the clip is not gameplay, or anything fails.
    """
    if gaming_layout_mode() != "auto":
        return None
    slice_kw: Dict[str, Any] = {}
    if keep_ranges and len(keep_ranges) >= 2:
        slice_kw["keep_ranges"] = keep_ranges
        if output_offsets is not None:
            slice_kw["output_offsets"] = output_offsets
    elif clip_duration is not None:
        slice_kw["clip_start"] = clip_start
        slice_kw["clip_duration"] = clip_duration
    try:
        profiles = (
            analyze_gaming_clip(path, width, height, duration, **slice_kw)
            if slice_kw
            else analyze_gaming_clip(path, width, height, duration)
        )
        for profile in profiles:
            logger.info("Gaming analysis: %s", profile.summary())
        profiles = _seen_screen(profiles, path, width, height, duration, slice_kw)
        _without_absent_cameras(profiles, path, duration, slice_kw)
        if not profiles:
            return None
        if profiles[0].picture is not None:
            return build_picture_layout(profiles[0], duration)
        if profiles[0].split_ranges:
            return build_split_layout(profiles[0], duration)
        if len(profiles) == 1 and not profiles[0].active:
            return build_gaming_layout(profiles[0], duration)
        return build_camera_layouts(profiles, duration)
    except Exception as exc:  # noqa: BLE001 - detection never breaks a render
        logger.warning("Gaming layout failed (%s); using the regular layout", exc)
        return None
