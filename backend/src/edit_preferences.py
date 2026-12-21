"""Bounded preferences inferred from matched, explicitly rated pairs."""
from __future__ import annotations

import math

KINDS = ("irl", "action", "dialogue")
FEATURES = ("question", "context", "pace")


def normalize_profile(data: object) -> dict:
    profile = {}
    if isinstance(data, dict):
        for kind in KINDS:
            row = data.get(kind)
            if not isinstance(row, dict):
                continue
            weights = {k: round(v, 4) for k, v in row.items()
                       if k in FEATURES and type(v) in (int, float) and -1 <= v <= 1 and v}
            if weights:
                profile[kind] = weights
    return profile


def learn_profile(labels: list[str], pairs: list[dict], votes: list[list[str]]) -> dict:
    """Each source contributes at most one observation per measured difference.

    Pair features are right minus left in label order, independent of A/B
    presentation. Ties pull estimates towards zero. Two neutral observations
    shrink small samples, and the opening vote cannot train the overall pace.
    """
    if len(labels) != 2 or len(set(labels)) != 2 or "Tie" in labels or len(pairs) != len(votes):
        raise ValueError("Expected one matched vote per pair and two distinct labels.")
    totals = {}
    for pair, row in zip(pairs, votes):
        if len(row) != 3 or not all(v in [*labels, "Tie"] for v in row):
            raise ValueError("Unknown vote or incomplete ballot.")
        opening, story, publish = [0 if v == "Tie" else 1 if v == labels[1] else -1 for v in row]
        for kind, weights in normalize_profile(pair).items():
            for key, delta in weights.items():
                outcome = (story if key == "pace" else opening) * .7 + publish * .3
                observations = totals.setdefault(kind, {}).setdefault(key, [])
                observations.append(delta * outcome)
    return normalize_profile({kind: {k: sum(values) / (2 + len(values)) for k, values in row.items()}
                              for kind, row in totals.items()})


def differences(left: dict, right: dict) -> dict:
    """Compare drafts of the same scene. Never infer pacing from duration alone."""
    kind = left.get("kind")
    if kind not in KINDS or kind != right.get("kind"):
        raise ValueError("Use matching review categories.")
    values = {}
    for key in FEATURES:
        if key not in left or key not in right:
            continue
        a, b = left[key], right[key]
        if any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1 for v in (a, b)):
            raise ValueError("Expected feature values in [0, 1].")
        values[key] = b - a
    return normalize_profile({kind: values})
