#!/usr/bin/env python3
"""Synthesizes a 24.0s, 150 BPM drift-phonk + edit-SFX stereo soundtrack.

Timeline alignment at 30 FPS (150 BPM -> 0.400s/beat = 12 frames/beat, 48 frames/bar):
  Bar  1 (f  0.. 47,  0.00.. 1.60s): Intro callout (filtered pad + muffled cowbell tease + hits)
  Bar  2 (f 48.. 95,  1.60.. 3.20s): VS face-off (snare buildup + riser sweep + bass pulses)
  Bar  3 (f 96..143,  3.20.. 4.80s): Pre-drop tension -> beat cut at f120 -> metallic scissor SNIP at f136..143
  Bar  4 (f144..191,  4.80.. 6.40s): DROP! Round 1 (Self-Hosting)   | Point slam at f168
  Bar  5 (f192..239,  6.40.. 8.00s):       Round 2 (Watermarks)     | Point slam at f216
  Bar  6 (f240..287,  8.00.. 9.60s):       Round 3 (Source Code)    | Point slam at f264
  Bar  7 (f288..335,  9.60..11.20s):       Round 4 (AI Models)      | Point slam at f312
  Bar  8 (f336..383, 11.20..12.80s):       Round 5 (Limits & Cost)  | Point slam at f360
  Bar  9 (f384..431, 12.80..14.40s):       Round 6 (Automation)     | Point slam at f408
  Bar 10 (f432..479, 14.40..16.00s):       Round 7 (Platforms)      | Point slam at f456 + mini riser
  Bar 11 (f480..527, 16.00..17.60s): MEGA DROP 2: "7 - 0 / MOGGED." (octave cowbell + heavy 808)
  Bar 12 (f528..575, 17.60..19.20s): Velocity Showcase Cuts 1 & 2 (whoosh at f528, f552)
  Bar 13 (f576..623, 19.20..20.80s): Velocity Showcase Cuts 3 & 4 (whoosh at f576, f600)
  Bar 14 (f624..671, 20.80..22.40s): Outro Mic Drop (sub tail + shimmer + final kick)
  Bar 15 (f672..719, 22.40..24.00s): Outro decay fade
"""

from __future__ import annotations

import math
import subprocess
import wave
from pathlib import Path

import numpy as np

SR = 48000
FPS = 30
BPM = 150.0
BEAT_SEC = 60.0 / BPM  # 0.400s exact
BAR_SEC = BEAT_SEC * 4.0  # 1.600s exact
TOTAL_FRAMES = 720
DURATION = TOTAL_FRAMES / FPS  # 24.000s exact
N_SAMPLES = int(round(DURATION * SR))

RNG = np.random.default_rng(42)


def frame_to_sample(frame: float) -> int:
    return int(round((frame / FPS) * SR))


def midi_to_hz(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69.0) / 12.0))


def biquad_filter(x: np.ndarray, kind: str, freq: float, q: float = 0.707) -> np.ndarray:
    """Simple pure-NumPy second-order IIR biquad filter (FFT-accelerated isn't needed for short buffers;
    we use FFT frequency-domain shaping for crisp zero-phase-drift musical filters)."""
    n = len(x)
    if n == 0:
        return x
    freqs = np.fft.rfftfreq(n, d=1.0 / SR)
    spec = np.fft.rfft(x)
    f0 = max(freq, 1.0)
    ratio = freqs / f0
    if kind == "lp":
        # 24dB/oct smooth lowpass
        gain = 1.0 / np.sqrt(1.0 + (ratio ** 8))
    elif kind == "hp":
        # 24dB/oct smooth highpass
        gain = 1.0 / np.sqrt(1.0 + (1.0 / np.maximum(ratio, 1e-6)) ** 8)
    elif kind == "bp":
        bw = f0 / max(q, 0.2)
        gain = 1.0 / np.sqrt(1.0 + ((freqs - f0) / (bw * 0.5)) ** 4)
    else:
        gain = np.ones_like(freqs)
    return np.fft.irfft(spec * gain, n=n)


def add_stereo(buf: np.ndarray, start_sample: int, sig: np.ndarray, pan: float = 0.0, gain: float = 1.0) -> None:
    """Mix mono or stereo signal into stereo master buffer [N, 2]. pan in [-1, 1]."""
    if start_sample >= N_SAMPLES:
        return
    if start_sample < 0:
        sig = sig[-start_sample:]
        start_sample = 0
    end = min(start_sample + len(sig), N_SAMPLES)
    length = end - start_sample
    if length <= 0:
        return
    chunk = sig[:length]
    if chunk.ndim == 1:
        angle = (pan + 1.0) * (math.pi / 4.0)
        l_gain = math.cos(angle) * gain
        r_gain = math.sin(angle) * gain
        buf[start_sample:end, 0] += chunk * l_gain
        buf[start_sample:end, 1] += chunk * r_gain
    else:
        buf[start_sample:end, 0] += chunk[:, 0] * gain
        buf[start_sample:end, 1] += chunk[:, 1] * gain


def synth_kick(dur: float = 0.22, punch: float = 1.0) -> np.ndarray:
    n = int(SR * dur)
    t = np.arange(n) / SR
    # Pitch drop from 175 Hz -> 46 Hz
    freq = 46.0 + 135.0 * np.exp(-t / 0.022)
    phase = 2.0 * np.pi * np.cumsum(freq) / SR
    body = np.sin(phase) * np.exp(-t / 0.068)
    # Crisp transient click
    click = RNG.standard_normal(n) * np.exp(-t / 0.0035)
    click = biquad_filter(click, "bp", 2600.0, q=1.2) * 0.35
    sig = np.tanh((body * 1.6 + click) * (1.25 * punch))
    fade = np.minimum(1.0, (n - np.arange(n)) / 120.0)
    return sig * fade


def synth_808(midi: float, dur: float, drive: float = 2.6, slide_to_midi: float | None = None) -> np.ndarray:
    n = int(SR * dur)
    t = np.arange(n) / SR
    f0 = midi_to_hz(midi)
    if slide_to_midi is not None:
        f1 = midi_to_hz(slide_to_midi)
        slide_env = 1.0 / (1.0 + np.exp(-(t - dur * 0.55) / 0.028))
        freq = f0 * (1.0 - slide_env) + f1 * slide_env
    else:
        freq = np.full(n, f0)
    # Subtle attack pitch punch
    freq = freq + 55.0 * np.exp(-t / 0.014)
    phase = 2.0 * np.pi * np.cumsum(freq) / SR
    # Fundamental + slight 2nd harmonic warmth for phone-speaker audibility
    raw = np.sin(phase) + 0.18 * np.sin(2.0 * phase)
    env = (1.0 - np.exp(-t / 0.004)) * np.exp(-t / max(dur * 0.85, 0.12))
    # Tail release
    rel = np.minimum(1.0, (n - np.arange(n)) / int(SR * 0.015))
    sat = np.tanh(raw * drive) / np.tanh(drive)
    # Keep low-mid grit controlled
    sat = biquad_filter(sat, "lp", 360.0)
    return sat * env * rel


def synth_cowbell(midi: float, dur: float = 0.24, bright: float = 1.0) -> np.ndarray:
    """Authentic TR-808 Drift Phonk metallic cowbell (dual detuned square waves @ 1:1.483)."""
    n = int(SR * dur)
    t = np.arange(n) / SR
    f1 = midi_to_hz(midi)
    f2 = f1 * 1.483
    sq1 = np.sign(np.sin(2.0 * np.pi * f1 * t))
    sq2 = np.sign(np.sin(2.0 * np.pi * f2 * t))
    raw = 0.55 * sq1 + 0.45 * sq2
    # Bandpass around the metallic sweet spot
    filt = biquad_filter(raw, "bp", f1 * (1.35 if bright >= 1.0 else 0.95), q=1.7)
    filt += 0.25 * biquad_filter(raw, "bp", f1 * 2.4, q=2.5) * bright
    env = (1.0 - np.exp(-t / 0.0012)) * (0.72 * np.exp(-t / 0.042) + 0.28 * np.exp(-t / 0.14))
    sig = np.tanh(filt * 1.9) * env
    return sig


def synth_snare(dur: float = 0.19, clap_layer: bool = True) -> np.ndarray:
    n = int(SR * dur)
    t = np.arange(n) / SR
    # Body tone
    tone = np.sin(2.0 * np.pi * (205.0 + 90.0 * np.exp(-t / 0.012)) * t) * np.exp(-t / 0.032)
    # Snare wire noise
    noise = biquad_filter(RNG.standard_normal(n), "bp", 2200.0, q=0.8) * np.exp(-t / 0.058)
    sig = 0.55 * tone + 0.85 * noise
    if clap_layer:
        # 3 micro-delayed handclap bursts
        clap = np.zeros(n)
        for ms in (0.0, 0.008, 0.017):
            idx = int(ms * SR)
            rem = n - idx
            if rem > 0:
                tc = np.arange(rem) / SR
                burst = biquad_filter(RNG.standard_normal(rem), "bp", 1500.0, q=1.1) * np.exp(-tc / 0.022)
                clap[idx:] += burst * 0.45
        sig += clap
    return np.tanh(sig * 1.5)


def synth_hat(dur: float = 0.06, open_hat: bool = False) -> np.ndarray:
    n = int(SR * dur)
    t = np.arange(n) / SR
    noise = RNG.standard_normal(n)
    # Metallic ring modulation for crisp trap hat
    ring = (
        np.sign(np.sin(2 * np.pi * 3180 * t))
        + np.sign(np.sin(2 * np.pi * 4730 * t))
        + np.sign(np.sin(2 * np.pi * 6940 * t))
    ) / 3.0
    raw = 0.7 * noise + 0.3 * ring
    filt = biquad_filter(raw, "hp", 7200.0)
    decay = 0.095 if open_hat else 0.018
    env = (1.0 - np.exp(-t / 0.0008)) * np.exp(-t / decay)
    return filt * env


def synth_riser(dur: float, f_start: float = 180.0, f_end: float = 3400.0) -> np.ndarray:
    n = int(SR * dur)
    t = np.arange(n) / SR
    prog = t / max(dur, 1e-6)
    # Rising pitch saw-ish whine + noise sweep
    freq = f_start * ((f_end / f_start) ** (prog ** 1.5))
    phase = 2.0 * np.pi * np.cumsum(freq) / SR
    tone = np.tanh(np.sin(phase) * 1.4 + 0.4 * np.sin(2 * phase)) * 0.35
    noise = RNG.standard_normal(n)
    # Modulate noise brightness over time by blending low/high bands
    low_n = biquad_filter(noise, "bp", 600.0, q=0.9)
    mid_n = biquad_filter(noise, "bp", 1800.0, q=1.0)
    hi_n = biquad_filter(noise, "hp", 3600.0)
    swept_n = low_n * (1.0 - prog) + mid_n * np.sin(prog * np.pi) + hi_n * (prog ** 1.6)
    env = (prog ** 2.2) * np.minimum(1.0, (n - np.arange(n)) / 240.0)
    return (tone + swept_n * 0.7) * env


def synth_impact_boom(dur: float = 0.85, pitch_high: float = 135.0, pitch_low: float = 36.0) -> np.ndarray:
    n = int(SR * dur)
    t = np.arange(n) / SR
    freq = pitch_low + (pitch_high - pitch_low) * np.exp(-t / 0.055)
    phase = 2.0 * np.pi * np.cumsum(freq) / SR
    sub = np.sin(phase) * np.exp(-t / 0.34)
    crack = biquad_filter(RNG.standard_normal(n), "bp", 1800.0, q=0.7) * np.exp(-t / 0.035) * 0.65
    return np.tanh((sub * 1.7 + crack) * 1.35)


def synth_point_slam(dur: float = 0.38) -> np.ndarray:
    """Punchy impact + crisp metallic upward confirm ping for each SupoClip point (1-0 .. 7-0)."""
    n = int(SR * dur)
    t = np.arange(n) / SR
    # Sub punch
    freq = 48.0 + 110.0 * np.exp(-t / 0.018)
    sub = np.sin(2.0 * np.pi * np.cumsum(freq) / SR) * np.exp(-t / 0.09) * 0.75
    # Crisp metallic blade chime (F#5 + C#6)
    ping = (
        0.55 * np.sin(2.0 * np.pi * midi_to_hz(78) * t)
        + 0.45 * np.sin(2.0 * np.pi * midi_to_hz(85) * t)
        + 0.25 * np.sin(2.0 * np.pi * midi_to_hz(90) * t)
    ) * np.exp(-t / 0.075)
    transient = biquad_filter(RNG.standard_normal(n), "hp", 3500.0) * np.exp(-t / 0.008) * 0.4
    return np.tanh((sub + ping * 0.55 + transient) * 1.3)


def synth_scissor_snip(dur: float = 0.26) -> np.ndarray:
    """Sharp double metallic blade SHING-SNIP right before the main drop."""
    n = int(SR * dur)
    t = np.arange(n) / SR
    # Blade slide + snap
    blade_freqs = [3120.0, 5480.0, 8190.0, 11200.0]
    ring = np.zeros(n)
    for i, bf in enumerate(blade_freqs):
        # Slight upward scrape then crisp snap at 0.07s
        f_env = bf * (1.0 + 0.06 * np.exp(-t / 0.04))
        ph = 2.0 * np.pi * np.cumsum(f_env) / SR
        ring += np.sin(ph) * (0.4 / (i + 1))
    env1 = (1.0 - np.exp(-t / 0.002)) * np.exp(-t / 0.055)
    # Second sharper snap at t=0.085s
    t2 = np.maximum(0.0, t - 0.085)
    mask2 = (t >= 0.085).astype(float)
    env2 = mask2 * (1.0 - np.exp(-t2 / 0.001)) * np.exp(-t2 / 0.045)
    scrape = biquad_filter(RNG.standard_normal(n), "hp", 5500.0) * (env1 * 0.6 + env2 * 1.1)
    return np.tanh((ring * (env1 * 0.7 + env2 * 1.4) + scrape * 0.55) * 1.6)


def synth_whoosh(dur: float = 0.26) -> np.ndarray:
    n = int(SR * dur)
    t = np.arange(n) / SR
    prog = t / dur
    env = np.sin(prog * np.pi) ** 1.8
    noise = RNG.standard_normal(n)
    lo = biquad_filter(noise, "bp", 550.0, q=0.9)
    hi = biquad_filter(noise, "bp", 2800.0, q=1.0)
    return (lo * (1.0 - prog) + hi * prog) * env * 0.75


def synth_dark_pad(dur: float, midi_notes: list[float], cutoff: float = 620.0) -> np.ndarray:
    n = int(SR * dur)
    t = np.arange(n) / SR
    l_sig = np.zeros(n)
    r_sig = np.zeros(n)
    for m in midi_notes:
        f = midi_to_hz(m)
        for det in (-0.18, 0.0, 0.18):
            fl = f * (2.0 ** (det / 1200.0))
            fr = f * (2.0 ** ((-det) / 1200.0))
            # Soft sawtooth (sum of first 6 harmonics)
            for h in range(1, 7):
                amp = 1.0 / (h ** 1.15)
                l_sig += amp * np.sin(2.0 * np.pi * fl * h * t)
                r_sig += amp * np.sin(2.0 * np.pi * fr * h * t)
    l_sig = biquad_filter(l_sig, "lp", cutoff)
    r_sig = biquad_filter(r_sig, "lp", cutoff)
    # Normalize
    peak = max(np.max(np.abs(l_sig)), np.max(np.abs(r_sig)), 1e-6)
    out = np.stack([l_sig, r_sig], axis=1) / peak
    fade_in = np.minimum(1.0, t / 0.18)
    fade_out = np.minimum(1.0, (dur - t) / 0.25)
    return out * (fade_in * fade_out)[:, None]


def build_track() -> np.ndarray:
    master = np.zeros((N_SAMPLES, 2), dtype=np.float64)

    kick = synth_kick(0.22, punch=1.1)
    kick_hard = synth_kick(0.25, punch=1.35)
    snare = synth_snare(0.19, clap_layer=True)
    snare_tight = synth_snare(0.12, clap_layer=False)
    hat_closed = synth_hat(0.045, open_hat=False)
    hat_open = synth_hat(0.16, open_hat=True)
    point_slam = synth_point_slam(0.38)
    whoosh = synth_whoosh(0.24)

    # ------------------------------------------------------------------
    # 1. DARK ATMOSPHERIC PAD BED (F# minor: F#2=42, C#3=49, F#3=54, A3=57)
    # ------------------------------------------------------------------
    intro_pad = synth_dark_pad(4.0, [42, 49, 54, 57], cutoff=480.0)
    add_stereo(master, frame_to_sample(0), intro_pad, gain=0.22)

    climax_pad = synth_dark_pad(4.8, [42, 49, 54, 57, 61], cutoff=950.0)
    add_stereo(master, frame_to_sample(480), climax_pad, gain=0.20)

    outro_pad = synth_dark_pad(3.2, [42, 49, 54, 61], cutoff=600.0)
    add_stereo(master, frame_to_sample(624), outro_pad, gain=0.26)

    # ------------------------------------------------------------------
    # 2. ACT 1: INTRO CALLOUT & BUILDUP (Bars 1-3, frames 0..143)
    # ------------------------------------------------------------------
    # Bar 1 (f0..47): 4 punchy intro beat hits + muffled cowbell tease
    for b in range(4):
        f = b * 12
        add_stereo(master, frame_to_sample(f), synth_impact_boom(0.45, 110, 42), gain=0.45 if b < 3 else 0.62)
        cb_note = [66, 66, 67, 66][b]  # F#4, F#4, G4, F#4
        add_stereo(master, frame_to_sample(f), synth_cowbell(cb_note, 0.22, bright=0.55), pan=(-0.25 if b % 2 == 0 else 0.25), gain=0.26)

    # Bar 2 (f48..95): VS Face-Off! Massive hit at f48 + snare buildup + riser
    add_stereo(master, frame_to_sample(48), synth_impact_boom(0.8, 145, 36), gain=0.72)
    add_stereo(master, frame_to_sample(48), synth_riser(3.0, 160.0, 3600.0), gain=0.38)
    # Heartbeat kicks on Bar 2 + Bar 3 first half
    for f in (48, 60, 72, 84, 96, 102, 108, 114):
        add_stereo(master, frame_to_sample(f), kick, gain=0.58)
    # Accelerating snare roll from f72 to f118
    roll_frames = [72, 78, 84, 90, 96, 99, 102, 105, 108, 110, 112, 114, 116, 118]
    for idx, f in enumerate(roll_frames):
        g = 0.22 + 0.45 * (idx / len(roll_frames))
        add_stereo(master, frame_to_sample(f), snare_tight, pan=math.sin(idx) * 0.2, gain=g)

    # Bar 3 second half (f120..143): Iconic phonk silence -> sub thud -> SCISSOR SNIP into the DROP!
    add_stereo(master, frame_to_sample(120), synth_impact_boom(0.5, 95, 38), gain=0.55)
    add_stereo(master, frame_to_sample(135), synth_scissor_snip(0.28), pan=0.0, gain=0.82)

    # ------------------------------------------------------------------
    # 3. ACT 2 & 3: MAIN PHONK BEAT ENGINE (Bars 4..13, frames 144..623)
    # ------------------------------------------------------------------
    # Classic dark F# Phrygian drift-phonk cowbell riff (16th-note grid: 16 steps/bar = 3 frames/step)
    # Pattern A (odd bars) and Pattern B (even bars) for hypnotic drive
    # MIDI: F#4=66, G4=67, A4=69, E4=64, C#4=61, D4=62, B4=71
    riff_a = [
        (0, 66, 0.24),
        (2, 66, 0.18),
        (3, 67, 0.22),
        (5, 66, 0.18),
        (6, 64, 0.24),
        (8, 66, 0.24),
        (10, 69, 0.22),
        (12, 67, 0.22),
        (14, 66, 0.20),
        (15, 64, 0.16),
    ]
    riff_b = [
        (0, 66, 0.24),
        (2, 66, 0.18),
        (3, 67, 0.22),
        (5, 66, 0.18),
        (6, 64, 0.22),
        (8, 61, 0.24),
        (10, 62, 0.22),
        (12, 64, 0.22),
        (14, 67, 0.22),
        (15, 66, 0.16),
    ]

    # 808 bassline per bar (MIDI: F#1=30, G1=31, E1=28, D1=26, A1=33)
    bass_patterns = [
        [(0, 30, 0.55, None), (6, 30, 0.35, None), (8, 31, 0.45, None), (12, 30, 0.38, 28)],
        [(0, 30, 0.55, None), (6, 28, 0.35, None), (8, 26, 0.48, None), (12, 28, 0.38, 30)],
    ]

    for bar_idx in range(3, 13):  # Bars 4..13 (0-indexed: 3..12 -> frames 144..623)
        bar_start = bar_idx * 48
        is_climax = bar_idx >= 10  # Bars 11..13 (frames 480..623)
        is_round_bar = 3 <= bar_idx <= 9  # Bars 4..10 = Rounds 1..7

        # Kicks: heavy trap bounce (steps 0, 6, 8, 11, 14 — with extra stomp on beat 3 = step 8!)
        kick_steps = [0, 6, 8, 14] if not is_climax else [0, 3, 6, 8, 11, 14]
        for step in kick_steps:
            f = bar_start + step * 3
            k_sig = kick_hard if step in (0, 8) else kick
            add_stereo(master, frame_to_sample(f), k_sig, gain=0.86 if step in (0, 8) else 0.72)

        # Snares / Claps on beats 2 & 4 (steps 4 & 12)
        for step in (4, 12):
            f = bar_start + step * 3
            add_stereo(master, frame_to_sample(f), snare, gain=0.68 if not is_climax else 0.76)

        # Hi-hats: steady 8ths (even steps) + sizzling 16th/32nd rolls near bar end
        for step in range(0, 16, 2):
            f = bar_start + step * 3
            is_open = step == 14
            add_stereo(
                master,
                frame_to_sample(f),
                hat_open if is_open else hat_closed,
                pan=0.22 if step % 4 == 0 else -0.22,
                gain=0.24 if is_open else 0.28,
            )
        # Trap hi-hat triplet/16th roll on steps 12..15 every 2nd bar or during climax
        if bar_idx % 2 == 1 or is_climax:
            for sub in range(8):
                f = bar_start + 36 + sub * 1.5
                add_stereo(master, frame_to_sample(f), hat_closed, pan=-0.35 + 0.1 * sub, gain=0.20)

        # Distorted 808 sub bass
        bp = bass_patterns[bar_idx % 2]
        for step, midi, dur, slide_to in bp:
            f = bar_start + step * 3
            b_sig = synth_808(midi, dur, drive=3.0 if is_climax else 2.5, slide_to_midi=slide_to)
            add_stereo(master, frame_to_sample(f), b_sig, gain=0.68 if is_climax else 0.62)

        # Drift Phonk Cowbell Lead!
        riff = riff_a if (bar_idx % 2 == 1) else riff_b
        for step, midi, dur in riff:
            f = bar_start + step * 3
            cb = synth_cowbell(midi, dur, bright=1.15 if is_climax else 1.0)
            pan = 0.18 if step % 4 < 2 else -0.18
            add_stereo(master, frame_to_sample(f), cb, pan=pan, gain=0.40 if is_climax else 0.36)
            # Subtle stereo slapback echo (1.5 frames = 50ms)
            add_stereo(master, frame_to_sample(f + 1.5), cb, pan=-pan * 1.4, gain=0.12)
            # Climax octave layer for massive hype!
            if is_climax and step in (0, 3, 6, 8, 10, 12):
                cb_hi = synth_cowbell(midi + 12, dur * 0.85, bright=1.2)
                add_stereo(master, frame_to_sample(f), cb_hi, pan=-pan, gain=0.22)

        # Round Point Slam SFX on Beat 3 (bar_start + 24) of every round (1-0 through 7-0!)
        if is_round_bar:
            add_stereo(master, frame_to_sample(bar_start + 24), point_slam, gain=0.62)

    # Mega Drop Impact at Drop 1 (f144) and Drop 2 (f480)
    add_stereo(master, frame_to_sample(144), synth_impact_boom(0.95, 165, 34), gain=0.88)
    # Mini riser leading from end of Round 7 into "7 - 0 MOGGED."
    add_stereo(master, frame_to_sample(456), synth_riser(0.80, 300.0, 3800.0), gain=0.42)
    add_stereo(master, frame_to_sample(480), synth_impact_boom(1.05, 175, 32), gain=0.95)
    # "MOGGED." stamp slam at f504
    add_stereo(master, frame_to_sample(504), point_slam, gain=0.72)

    # Velocity showcase whooshes (f528, f552, f576, f600)
    for wf in (528, 552, 576, 600):
        add_stereo(master, frame_to_sample(wf - 3), whoosh, pan=0.25 if (wf // 24) % 2 == 0 else -0.25, gain=0.52)

    # ------------------------------------------------------------------
    # 4. ACT 4: OUTRO MIC DROP (Bars 14-15, frames 624..719)
    # ------------------------------------------------------------------
    add_stereo(master, frame_to_sample(624), synth_impact_boom(1.3, 150, 34), gain=0.85)
    add_stereo(master, frame_to_sample(624), synth_808(30, 1.4, drive=2.2), gain=0.55)
    # Final iconic scissor snip + resolve cowbell chord
    add_stereo(master, frame_to_sample(624), synth_scissor_snip(0.24), gain=0.45)
    add_stereo(master, frame_to_sample(648), synth_cowbell(66, 0.35, bright=0.8), pan=-0.2, gain=0.28)
    add_stereo(master, frame_to_sample(660), synth_cowbell(73, 0.45, bright=0.85), pan=0.2, gain=0.24)

    # ------------------------------------------------------------------
    # 5. MASTER BUS: SOFT-CLIP LIMITER, CLEAN FADE-OUT & NORMALIZATION
    # ------------------------------------------------------------------
    # Subtle analog bus glue
    master = np.tanh(master * 1.18) / np.tanh(1.18)
    # Smooth 0.4s tail fade-out at very end (23.6s..24.0s)
    fade_n = int(SR * 0.40)
    master[-fade_n:, :] *= np.linspace(1.0, 0.0, fade_n)[:, None]
    # Normalize to -0.8 dBFS
    peak = float(np.max(np.abs(master)))
    if peak > 0:
        master = master * (0.91 / peak)

    return master


def main() -> None:
    out_dir = Path(__file__).resolve().parent.parent / "public" / "media"
    out_dir.mkdir(parents=True, exist_ok=True)
    wav_path = out_dir / "beat.wav"
    mp3_path = out_dir / "beat.mp3"

    audio = build_track()
    pcm = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)

    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())

    subprocess.run(
        ["ffmpeg", "-y", "-i", str(wav_path), "-codec:a", "libmp3lame", "-b:a", "192k", str(mp3_path)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    wav_path.unlink(missing_ok=True)
    print(f"Generated {mp3_path} ({DURATION:.2f}s @ {BPM:.0f} BPM, {SR} Hz stereo)")


if __name__ == "__main__":
    main()
