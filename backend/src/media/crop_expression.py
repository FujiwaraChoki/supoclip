"""Depth-safe ffmpeg crop-x expressions.

A moving crop's x is a piecewise-linear function of ``t``. Written as a chain
of ``if(lt(t,a),x,if(...))`` it nests once per keyframe, and ffmpeg rejects the
filter outright once the chain passes roughly 95 levels. Everything that
builds a time-varying crop goes through here instead.
"""

from typing import List, Sequence, Tuple

# Most linear pieces one crop expression carries. Each costs about 75
# characters, so this keeps the filter argument far below the kernel's
# 128 KiB per-argument limit however long the clip is.
MAX_CROP_PIECES = 600


def build_crop_x_expression(pieces: Sequence[Tuple[float, float, float, float]]) -> str:
    """Crop-x expression from linear pieces (start, end, x_start, x_end).

    Each piece is gated by a time window, so constant pieces give hard cuts and
    sloped ones a tracked pan. ffmpeg's expression parser has a fixed budget of
    about 100 nested levels (each function call, bracket and chained operator
    spends one) and fails with "Missing ')' or too many args" past it, so the
    sum is grouped as a balanced tree: nesting grows with log2(pieces), never
    with the clip's length. The result is rounded to an even x for clean chroma
    subsampling.
    """
    if not pieces:
        return "0"
    if len(pieces) == 1 and pieces[0][2] == pieces[0][3]:
        return str(int(round(pieces[0][2] / 2.0)) * 2)

    terms: List[str] = []
    last = len(pieces) - 1
    for index, (a, b, x0, x1) in enumerate(pieces):
        if index == 0:
            window = f"(1-gte(t\\,{b:.3f}))"  # also covers ffmpeg's t=NAN init
        elif index == last:
            window = f"gte(t\\,{a:.3f})"
        else:
            window = f"(gte(t\\,{a:.3f})-gte(t\\,{b:.3f}))"
        if abs(x1 - x0) < 0.5 or b - a <= 1e-3:
            value = f"{int(round(x0))}"
        else:
            value = f"({x0:.1f}+({x1 - x0:.1f})*(t-{a:.3f})/{b - a:.3f})"
        terms.append(f"{window}*{value}")

    def join(items: List[str]) -> str:
        if len(items) <= 4:
            return "+".join(items)
        middle = len(items) // 2
        return f"({join(items[:middle])})+({join(items[middle:])})"

    # ffmpeg evaluates x once with t=NAN while configuring; (t-a) in a sloped
    # piece would make the whole sum NaN, so answer with the first x there.
    first_x = int(round(pieces[0][2] / 2.0)) * 2
    return f"if(isnan(t)\\,{first_x}\\,trunc(({join(terms)})/2)*2)"


def pieces_from_keys(keys: Sequence[Tuple[float, float]], hold: bool = True) -> List[Tuple[float, float, float, float]]:
    """Linear pieces between consecutive keyframes (t, x).

    With ``hold`` the last x is kept after the last keyframe, as the nested
    ``if`` chain did; without it the next piece (another shot) takes over there.
    """
    pieces = [(t0, t1, float(x0), float(x1)) for (t0, x0), (t1, x1) in zip(keys, keys[1:])]
    if hold and keys:
        t_last, x_last = keys[-1]
        pieces.append((t_last, t_last, float(x_last), float(x_last)))
    return pieces
