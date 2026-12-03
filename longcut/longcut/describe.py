"""The YouTube description of a cut, filled into a template the creator can change.

Placeholders:

- ``{resumo}``: the model's two-sentence summary.
- ``{selecao}``: how the cut was made ("Trechos selecionados e reorganizados por tema a partir do vídeo original.").
- ``{credito}``: what the original is and whose ("Palestra "X", de Fulano, no Evento 2015 do Canal.").
- ``{link}``: the original video; ``{link_trecho}``: the same, at the cut's start (YouTube ``&t=``).
- ``{canal}``: the original channel or podcast.
- ``{licenca}``: the license, only when it is Creative Commons.
- ``{permissao}``: a line saying the owner allowed the cut, only when the creator says so.
- ``{direitos}``: "Todos os direitos ... pertencem a {canal}.", only when the original is not Creative Commons.
- ``{capitulos}``, ``{redes}`` (the creator's profiles, under a heading) and ``{hashtags}``.

A line that uses a placeholder with nothing to fill it is left out, so a file without a link or a known license
never shows "Licença: " with a gap. A heading line ending in ":" that is left with nothing under it goes too, and
so does a paragraph left empty.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Optional, Sequence

DEFAULT_TEMPLATE = """{resumo}

{selecao}

{credito}
🎥 Vídeo original: {link}
Canal: {canal}
Licença: {licenca}
{permissao}
{direitos}

{capitulos}

{redes}

{hashtags}"""

# Earlier defaults, kept so a saved copy of one still counts as "the default" and gets the new one.
PREVIOUS_DEFAULTS = (
    """{resumo}

🎙 Corte do {canal} – assista ao episódio completo:
👉 {link}

Todos os direitos do conteúdo pertencem ao {canal}.

{capitulos}

{redes}

{hashtags}""",
)

SELECTION_CONTINUOUS = "Trecho selecionado a partir do vídeo original."
SELECTION_STITCHED = "Trechos selecionados e reorganizados por tema a partir do vídeo original."
SOCIALS_HEADING = "📲 Minhas redes:"
PLACEHOLDERS = (
    "resumo", "selecao", "credito", "link_trecho", "link", "canal", "licenca", "permissao", "direitos",
    "capitulos", "redes", "hashtags",
)
_FIELD = re.compile(r"\{(" + "|".join(PLACEHOLDERS) + r")\}")
MAX_HASHTAGS = 8


def is_default(template: Optional[str]) -> bool:
    text = (template or "").replace("\r\n", "\n").strip()
    return not text or text in {DEFAULT_TEMPLATE.strip(), *(t.strip() for t in PREVIOUS_DEFAULTS)}


def rights_line(channel: Optional[str]) -> str:
    channel = " ".join((channel or "").split())
    return f"Todos os direitos do conteúdo original pertencem a {channel}." if channel else ""


def permission_line(permission: Optional[str], channel: Optional[str]) -> str:
    """``permission`` is the creator's own sentence, or "auto" for the standard one."""
    text = " ".join((permission or "").split())
    if text.lower() in {"auto", "on", "1", "true", "sim"}:
        channel = " ".join((channel or "").split())
        return f"Corte publicado com permissão de {channel}." if channel else "Corte publicado com permissão do dono do conteúdo."
    return text


def chapter_clock(seconds: float) -> str:
    """00:00 under an hour, 1:02:03 above, as in YouTube descriptions."""
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def hashtag(text: str) -> str:
    """'#Flow Podcast' -> '#flowpodcast': lowercase, no spaces, accents or punctuation."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    word = re.sub(r"[^a-z0-9_]", "", plain.lower())
    return f"#{word}" if word else ""


def hashtags_line(tags: Sequence[str]) -> str:
    seen: list[str] = []
    for tag in tags:
        clean = hashtag(tag)
        if clean and clean not in seen:
            seen.append(clean)
    return " ".join(seen[:MAX_HASHTAGS])


def socials_block(socials: Optional[str]) -> str:
    lines = [line.strip() for line in (socials or "").splitlines() if line.strip()]
    if not lines:
        return ""
    if lines[0].rstrip(":").lower() in {SOCIALS_HEADING.rstrip(":").lower(), "minhas redes", "📲 minhas redes"}:
        lines = lines[1:]
    return "\n".join([SOCIALS_HEADING, *lines]) if lines else ""


def render(
    template: Optional[str],
    *,
    summary: str,
    channel: Optional[str] = None,
    link: Optional[str] = None,
    timed_link: Optional[str] = None,
    chapters: str = "",
    socials: Optional[str] = None,
    hashtags: Sequence[str] = (),
    selection: str = "",
    credit: str = "",
    license: Optional[str] = None,
    permission: Optional[str] = None,
) -> str:
    values = {
        "resumo": " ".join(summary.split()),
        "selecao": " ".join(selection.split()),
        "credito": " ".join(credit.split()),
        "link": (link or "").strip(),
        "link_trecho": (timed_link or link or "").strip(),
        "canal": " ".join((channel or "").split()),
        "licenca": " ".join((license or "").split()),
        "permissao": permission_line(permission, channel),
        "direitos": "" if license else rights_line(channel),
        "capitulos": chapters.strip(),
        "redes": socials_block(socials),
        "hashtags": hashtags_line(hashtags),
    }
    text = (DEFAULT_TEMPLATE if is_default(template) else template).replace("\r\n", "\n")
    kept = []
    for paragraph in re.split(r"\n\s*\n", text):
        lines = []
        for line in paragraph.split("\n"):
            fields = _FIELD.findall(line)
            if fields and not all(values[f] for f in fields):
                continue
            filled = _FIELD.sub(lambda m: values[m.group(1)], line)
            if filled.strip():
                lines.append(filled.rstrip())
        # A heading ("...assista ao episódio completo:") whose line below was left out.
        while lines and lines[-1].endswith(":"):
            lines.pop()
        if lines:
            kept.append("\n".join(lines))
    return "\n\n".join(kept).strip()
