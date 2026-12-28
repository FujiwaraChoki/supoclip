"""Where one shot melts into the next (``media/dissolves.py``)."""

import numpy as np

from src.media.dissolves import melted_edge, melting


def _shot(seed, level=110, spread=60):
    import cv2

    rough = np.random.default_rng(seed).integers(level - spread, level + spread, (9, 16)).astype(np.float32)
    return cv2.resize(rough, (64, 36), interpolation=cv2.INTER_CUBIC)


def _film(one, other, before, length, after):
    mix = [one + (other - one) * i / length for i in range(1, length)]
    noise = np.random.default_rng(0)
    return np.stack([p + noise.normal(0, 1, p.shape) for p in [one] * before + mix + [other] * after]).astype(np.float32)


def test_a_dissolve_is_found_and_a_cut_a_pan_and_a_dimming_are_not():
    one, other = _shot(1), _shot(2)
    (first, last), = melting(_film(one, other, 10, 13, 8))
    assert abs(first - 9) <= 2 and abs(last - 22) <= 2
    assert melting(_film(one, other, 15, 1, 15)) == []
    wide = np.concatenate([one, other], axis=1)
    assert melting(np.stack([wide[:, i:i + 64] for i in range(0, 60, 2)])) == []
    assert melting(_film(one, one * 0.4, 10, 13, 8)) == []


def test_one_that_is_cut_off_at_the_edge_is_counted_whole():
    film = _film(_shot(1), _shot(2), 20, 13, 0)[:-3]                      # ends within the dissolve
    assert 8 <= melted_edge(film[::-1], 25, 0.8) <= 11
    assert melted_edge(film, 25, 0.8) == 0                                # nothing at the other end
    assert 16 <= melted_edge(np.repeat(film, 2, axis=0)[::-1], 50, 0.8) <= 22
    assert melted_edge(_film(_shot(1), _shot(2), 5, 13, 15)[::-1], 25, 0.8) == 0        # the next shot stays: it is part of the clip
