"""Drawn gameplay streams for the camera tests: a world that scrolls, a HUD, and a camera with a drawn person in it.

Nothing here is a recording. The heads are shaded enough for the real face detector (YuNet) to find them, so these
clips go through the analysis the renderer uses, with nothing patched.
"""

import subprocess
from pathlib import Path
from typing import Callable, Optional, Tuple

import cv2
import numpy as np

W, H, FPS = 1280, 720, 12
CORNER = (24, 220, 300, 190)           # x, y, w, h: a little way in from the left edge
OFF_CENTRE = (330, 30, 290, 180)       # reaches into the middle crop
BESIDE_CHAT = (960, 24, 290, 190)


def head(img: np.ndarray, cx: float, cy: float, size: float, turn: float = 0.0, mouth: float = 0.3) -> None:
    """A head and shoulders; ``size`` is the face's height."""
    s = 3
    hh, ww = int(size * 2.2), int(size * 2.6)
    c, m = np.zeros((hh * s, ww * s, 3), np.uint8), np.zeros((hh * s, ww * s), np.uint8)
    x, y, f = ww * s // 2, int(hh * s * 0.42), size * s

    def oval(im, ox, oy, a, b, colour, start=0, end=360, thick=-1):
        cv2.ellipse(im, (int(ox), int(oy)), (max(1, int(a)), max(1, int(b))), 0, start, end, colour, thick, cv2.LINE_AA)

    for im, jumper, skin, hair, face in ((c, (120, 70, 50), (110, 140, 190), (25, 35, 50), (150, 180, 225)), (m, 255, 255, 255, 255)):
        oval(im, x, y + f * 1.35, f, f * 0.72, jumper)
        cv2.rectangle(im, (int(x - f * 0.2), int(y + f * 0.3)), (int(x + f * 0.2), int(y + f * 0.8)), skin, -1)
        oval(im, x, y - f * 0.12, f * 0.46, f * 0.56, hair)
        oval(im, x, y, f * 0.39, f * 0.53, face)
    shade = c.copy()
    oval(shade, x + f * 0.2, y + f * 0.05, f * 0.2, f * 0.42, (110, 140, 190))
    c[:] = cv2.addWeighted(shade, 0.5, c, 0.5, 0)
    dx = turn * f * 0.12
    for side in (-1, 1):
        ex, ey = x + dx + side * f * 0.165, y - f * 0.06
        for a, b, colour in ((0.1, 0.055, (120, 145, 185)), (0.075, 0.038, (240, 240, 240)), (0.034, 0.036, (40, 50, 60)), (0.015, 0.015, (5, 5, 5))):
            oval(c, ex, ey, f * a, f * b, colour)
        oval(c, ex, ey - f * 0.09, f * 0.1, f * 0.03, (35, 45, 65), 180, 360, max(1, int(f * 0.03)))
    oval(c, x + dx * 1.3, y + f * 0.1, f * 0.05, f * 0.09, (125, 155, 200))
    for side in (-1, 1):
        oval(c, x + dx * 1.3 + side * f * 0.03, y + f * 0.16, f * 0.016, f * 0.01, (60, 80, 120))
    oval(c, x + dx, y + f * 0.29, f * 0.13, f * (0.025 + 0.05 * mouth), (70, 70, 170))
    oval(c, x + dx, y + f * 0.285, f * 0.1, f * (0.004 + 0.03 * mouth), (40, 30, 70))
    oval(c, x, y - f * 0.4, f * 0.37, f * 0.2, (25, 35, 50))
    c = cv2.resize(cv2.GaussianBlur(c, (0, 0), s * 0.8), (ww, hh), interpolation=cv2.INTER_AREA)
    m = cv2.resize(m, (ww, hh), interpolation=cv2.INTER_AREA)
    x0, y0 = int(cx - ww / 2), int(cy - hh * 0.42)
    ax, ay, bx, by = max(0, x0), max(0, y0), min(img.shape[1], x0 + ww), min(img.shape[0], y0 + hh)
    if bx > ax and by > ay:
        part = np.s_[ay - y0:by - y0, ax - x0:bx - x0]
        alpha = m[part][..., None] / 255.0
        img[ay:by, ax:bx] = (alpha * c[part] + (1 - alpha) * img[ay:by, ax:bx]).astype(np.uint8)


def world(seed: int = 1) -> Callable[[float], np.ndarray]:
    rng = np.random.default_rng(seed)
    land = np.full((H * 2, W * 4, 3), (120, 110, 90), np.uint8)
    for _ in range(900):
        x, y, a, b = int(rng.integers(0, W * 4)), int(rng.integers(0, H * 2)), int(rng.integers(20, 170)), int(rng.integers(20, 150))
        colour = [int(v) for v in rng.integers(20, 235, 3)]
        if rng.random() < 0.6:
            cv2.rectangle(land, (x, y), (x + a, y + b), colour, -1)
        else:
            cv2.circle(land, (x, y), a // 2, colour, -1)
    land = cv2.GaussianBlur(land, (0, 0), 1.2)

    def at(t: float) -> np.ndarray:
        x, y = int((t * 330) % (W * 3)), int(H / 2 + H * 0.4 * np.sin(t * 1.7))
        return land[y:y + H, x:x + W].copy()
    return at


def hud(frame: np.ndarray) -> None:
    cv2.rectangle(frame, (20, 20), (200, 200), (20, 20, 20), -1)
    for k in range(40, 200, 28):
        cv2.line(frame, (20, k), (200, k), (220, 220, 220), 1)
        cv2.line(frame, (k, 20), (k, 200), (220, 220, 220), 1)
    for x0, x1, text in ((24, 330, "HP 100/100"), (1010, 1256, "30/120")):
        cv2.rectangle(frame, (x0, 636), (x1, 698), (15, 15, 15), -1)
        cv2.putText(frame, text, (x0 + 12, 682), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 3)
    cv2.line(frame, (628, 360), (652, 360), (255, 255, 255), 2)
    cv2.line(frame, (640, 348), (640, 372), (255, 255, 255), 2)


def menu(frame: np.ndarray) -> None:
    frame[:] = (48, 40, 36)
    for i, text in enumerate(("INVENTORY", "CRAFTING", "SETTINGS", "QUIT GAME")):
        cv2.rectangle(frame, (420, 180 + i * 100), (860, 250 + i * 100), (90, 80, 70), -1)
        cv2.putText(frame, text, (450, 230 + i * 100), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (235, 235, 235), 2)


def chat(frame: np.ndarray, t: float) -> None:
    frame[230:600, 1040:1260] = (frame[230:600, 1040:1260] * 0.35).astype(np.uint8)
    for i in range(12):
        n = int(t * 1.5) + i
        cv2.putText(frame, f"viewer{n % 7}: gg {n * 37 % 991}", (1048, 255 + i * 30), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (230, 230, 230), 1, cv2.LINE_AA)


def camera(frame: np.ndarray, rect: Tuple[int, int, int, int], t: float, sway: float = 1.0, framed: bool = True) -> None:
    x, y, w, h = rect
    room = np.full((h, w, 3), (70, 58, 62), np.uint8)
    room = np.clip(room + np.linspace(0, 35, w)[None, :, None], 0, 255).astype(np.uint8)
    cv2.rectangle(room, (int(w * 0.06), int(h * 0.12)), (int(w * 0.24), int(h * 0.5)), (100, 85, 70), -1)
    cv2.rectangle(room, (int(w * 0.78), int(h * 0.1)), (int(w * 0.94), int(h * 0.6)), (50, 42, 40), -1)
    head(room, w / 2 + sway * w * 0.06 * np.sin(t * 2.1), h * 0.45 + sway * h * 0.03 * np.sin(t * 3.3), h * 0.42,
         turn=np.sin(t * 1.3), mouth=abs(np.sin(t * 7)))
    frame[y:y + h, x:x + w] = room
    if framed:
        cv2.rectangle(frame, (x, y), (x + w - 1, y + h - 1), (240, 240, 240), 3)


def stream(
    cam: Optional[Tuple[int, int, int, int]] = CORNER, *, with_hud: bool = True, with_chat: bool = False, framed: bool = True,
    sway: float = 1.0, scene: Callable[[float], str] = lambda _t: "play", character: Callable[[float], bool] = lambda _t: False,
) -> Callable[[float], np.ndarray]:
    """A stream's frame at a time. ``scene`` says when it shows a "menu" or a "cutscene" instead of "play"."""
    at = world()

    def draw(t: float) -> np.ndarray:
        frame, shown = at(t), scene(t)
        if shown == "menu":
            menu(frame)
        elif shown == "cutscene":
            frame[:] = cv2.GaussianBlur(at(t * 0.3 + 40), (0, 0), 6)
            frame[:90] = frame[-90:] = 0
            head(frame, 760 + 40 * np.sin(t), 330, 270, mouth=abs(np.sin(5 * t)))
        elif with_hud:
            hud(frame)
        if character(t):
            head(frame, 900 + 10 * np.sin(t * 3), 330, 130, mouth=0)
        if with_chat:
            chat(frame, t)
        if cam:
            camera(frame, cam, t, sway, framed)
        return frame
    return draw


def interview(t: float) -> np.ndarray:
    frame = np.full((H, W, 3), (60, 66, 72), np.uint8)
    cv2.rectangle(frame, (560, 120), (720, 420), (80, 95, 110), -1)
    head(frame, 330 + 6 * np.sin(t), 300, 230, mouth=abs(np.sin(6 * t)))
    head(frame, 950 + 6 * np.cos(t), 300, 230, mouth=abs(np.sin(5 * t + 1)))
    return frame


def write(path: Path, draw: Callable[[float], np.ndarray], seconds: float = 12.0) -> Path:
    process = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p", str(path)],
        stdin=subprocess.PIPE,
    )
    assert process.stdin is not None
    for i in range(int(seconds * FPS)):
        process.stdin.write(draw(i / FPS).tobytes())
    process.stdin.close()
    assert process.wait() == 0
    return path
