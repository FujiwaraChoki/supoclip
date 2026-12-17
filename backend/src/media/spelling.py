"""Apply account spellings to a private caption timeline, never to source text."""
import re
import unicodedata


def _punctuation(value: str) -> bool:
    return all(unicodedata.category(c).startswith("P") for c in value)


def _rules(corrections: list) -> list:
    rules = []
    for item in corrections[:100]:
        if not isinstance(item, dict):
            continue
        find, replace = item.get("find"), item.get("replace")
        if not all(isinstance(v, str) and v.strip() and len(v) <= 120 for v in (find, replace)):
            continue
        find = " ".join(find.split())
        rules.append((len(find.split()), re.compile(re.escape(find), re.IGNORECASE), replace.split()))
    return sorted(rules, key=lambda item: -item[0])


def correct_caption_words(
    words: list[dict], corrections: list, breaks: set[int] | None = None,
    *, selection: tuple[float, float] | None = None,
) -> tuple[list[dict], list[int]]:
    """Return words and source indices for speaker placement and passage breaks.

    Match the longest whole phrase once. A phrase cannot span two source cuts.
    Equal-length fixes retain word times. Insertions share only the matched span.
    """
    rules = _rules(corrections)
    if not rules:
        return words, list(range(len(words)))
    boundaries = breaks or set()
    result: list[dict] = []
    indices: list[int] = []
    i = 0
    while i < len(words):
        # Rules of the same length share the candidate phrase. A clip can
        # have many saved spellings but very few distinct phrase lengths.
        previous_length = 0
        for length, pattern, replacement in rules:
            if length != previous_length:
                previous_length = length
                original = ""
                source = words[i:i + length]
                if len(source) != length or any(j in boundaries for j in range(i + 1, i + length)):
                    continue
                if selection and any(w["end"] <= selection[0] or w["start"] >= selection[1] for w in source):
                    continue
                original = " ".join(str(w.get("text") or "").strip() for w in source)
            if not original:
                continue
            match = pattern.search(original)
            if match is None:
                continue
            before, after = original[:match.start()], original[match.end():]
            if not _punctuation(before + after):
                continue
            tokens = replacement.copy()
            tokens[0] = before + tokens[0]
            tokens[-1] += after
            if any(len(t) > 120 for t in tokens):
                continue
            start, end = source[0]["start"], source[-1]["end"]
            if len(tokens) != length:
                # Never stretch a partial word across a user's trim boundary.
                if end <= start or (selection and (start < selection[0] or end > selection[1])):
                    continue
            for j, token in enumerate(tokens):
                offset = min(j, length - 1)
                word = {**source[offset], "text": token}
                if len(tokens) != length:
                    word["start"] = start + (end - start) * j / len(tokens)
                    word["end"] = end if j == len(tokens) - 1 else start + (end - start) * (j + 1) / len(tokens)
                result.append(word)
                indices.append(i + offset)
            i += length
            break
        else:
            result.append(words[i])
            indices.append(i)
            i += 1
        if len(result) + len(words) - i > 5000:
            return words, list(range(len(words)))
    return result, indices


def correct_render_words(words: list[dict], corrections: list, offsets: list[float]) -> list[dict]:
    """Keep FX word identities unique when one spelling expands into multiple words."""
    from bisect import bisect_right

    spans = [bisect_right(offsets, word["start"]) for word in words]
    breaks = {i for i in range(1, len(spans)) if spans[i] != spans[i - 1]}
    corrected, indices = correct_caption_words(words, corrections, breaks)
    used = {w.get("id") for w in words}
    for i, original in enumerate(indices):
        if i and original == indices[i - 1]:
            name = f"spelling-{i}"
            while name in used:
                name += "-"
            corrected[i] = {**corrected[i], "id": name}
            used.add(name)
    return corrected
