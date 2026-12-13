"""Subpixel motion for time-varying portrait crops."""
from __future__ import annotations

from math import ceil
from typing import Sequence

Key = tuple[float, float]


def simplify_path(times: Sequence[float], offsets: Sequence[float], tolerance: float) -> list[Key]:
    """Bound interpolation error, retaining the ends of holds and of pans.

    Keeping a point only after a fixed displacement would start the next
    movement during the preceding hold. Split at the largest time-aligned
    error instead. Limit the filter size on long, busy shots.
    """
    if not times:
        return []
    tolerance = max(.001, tolerance)
    keep = {0, len(times) - 1}
    pending = [(0, len(times) - 1)]
    while pending:
        left, right = pending.pop()
        span = times[right] - times[left]
        if right <= left + 1 or span <= 0:
            continue
        slope = (offsets[right] - offsets[left]) / span
        error, index = max(
            (abs(offsets[i] - offsets[left] - slope * (times[i] - times[left])), i)
            for i in range(left + 1, right)
        )
        if error > tolerance:
            keep.add(index)
            if len(keep) > 90:
                return simplify_path(times, offsets, tolerance * 1.6)
            pending.extend(((left, index), (index, right)))
    # A straight run down to two endpoints would turn into one long
    # ease-in/ease-out. Preserve the approach and departure velocities.
    indices = sorted(keep)
    for left, right in zip(indices, indices[1:]):
        if (right - left > 2 and len(keep) <= 88
                and abs(offsets[right] - offsets[left]) > 10 * tolerance):
            keep.update((left + 1, right - 1))
    return [(times[i], offsets[i]) for i in sorted(keep)]


def pan_curve(keys: Sequence[Key]) -> str:
    """Monotone cubic Hermite interpolation on the source clock, in pixels.

    Adjacent intervals share a velocity. The harmonic mean of their slopes
    keeps each span inside its endpoints. Stop at holds, turns and shot edges.
    """
    if not keys:
        return "0"
    points = []
    for t, x in keys:
        if points and t <= points[-1][0]:
            continue
        points.append((t, x))
    if len(points) == 1:
        return f"{points[0][1]:.4f}"

    spans = [b[0] - a[0] for a, b in zip(points, points[1:])]
    slopes = [(b[1] - a[1]) / dt for a, b, dt in zip(points, points[1:], spans)]
    speed = [0.]
    for i, (a, b) in enumerate(zip(slopes, slopes[1:])):
        if a * b <= 0:
            speed.append(0.)
        else:
            u = 2 * spans[i + 1] + spans[i]
            v = spans[i + 1] + 2 * spans[i]
            speed.append((u + v) / (u / a + v / b))
    speed.append(0.)

    def curve(i: int, end: int) -> str:
        # Balance the tree to keep the FFmpeg expression parser shallow.
        if end - i > 1:
            mid = (i + end) // 2
            return f"if(gte(t\\,{points[mid][0]:.6f})\\,{curve(mid, end)}\\,{curve(i, mid)})"
        t, x = points[i]
        if i == len(spans) or slopes[i] == 0:
            return f"{x:.4f}"
        dt = spans[i]
        b = (3 * slopes[i] - 2 * speed[i] - speed[i + 1]) / dt
        a = (speed[i] + speed[i + 1] - 2 * slopes[i]) / (dt * dt)
        z = f"(t-{t:.6f})"
        return f"((({a:.9g}*{z}+{b:.9g})*{z}+{speed[i]:.9g})*{z}+{x:.4f})"

    path = curve(0, len(points))
    if points[0][0] > 0:
        return f"if(gte(t\\,{points[0][0]:.6f})\\,{path}\\,{points[0][1]:.4f})"
    return path


def precision_crop(
    width: int, height: int, crop_w: int, crop_h: int, x: str, y: str = "0",
    *, out_w: int = 1080, out_h: int = 1920,
) -> str:
    """Crop a narrow guard band, then resolve the remainder before final scaling.

    YUV420 crops snap to even source pixels. A single such step on a 480p
    source becomes eight pixels in portrait. Enlarge only the moving axes
    of the cropped region, with full chroma resolution for the fine crop.
    """
    moving_x = "t" in x and width - crop_w >= 2
    moving_y = "t" in y and height - crop_h >= 2
    if not moving_x and not moving_y:
        return f"crop={crop_w}:{crop_h}:x={x}:y={y}"

    def axis(value: str, moving: bool, size: int, limit: int, output: int) -> tuple[str, str, int]:
        if not moving:
            return value, "0", 1
        # About half an output pixel for a horizontal pan. Bound the
        # intermediate area when following both axes in an interview.
        factor = max(1, ceil(output * (1 if moving_x and moving_y else 2) / size))
        path = value.strip("'")
        coarse = f"'trunc(({path})/2)*2'"
        last = (limit - size - 2) // 2 * 2
        # At the far edge FFmpeg clamps the coarse crop. Include the two
        # guard pixels instead of wrapping the remainder back to zero.
        fine = (f"'if(gte(st(0\\,{path})\\,{last})\\,ld(0)-{last}\\,"
                f"mod(ld(0)\\,2))*{factor}'")
        return coarse, fine, factor

    cx, fx, sx = axis(x, moving_x, crop_w, width, out_w)
    cy, fy, sy = axis(y, moving_y, crop_h, height, out_h)
    w, h = crop_w + 2 * moving_x, crop_h + 2 * moving_y
    return (f"crop={w}:{h}:x={cx}:y={cy},"
            f"scale={w*sx}:{h*sy}:flags=lanczos,format=yuv444p,"
            f"crop={crop_w*sx}:{crop_h*sy}:x={fx}:y={fy}:exact=1,format=yuv420p")
