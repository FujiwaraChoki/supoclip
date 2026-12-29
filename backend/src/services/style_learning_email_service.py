"""The email after learning from somebody's clips: their styles are ready, or it didn't work.

It looks like the "clips ready" email and comes in the language the run was started in.
"""

from __future__ import annotations

from html import escape
from typing import Any, Mapping, Optional, Sequence

from ..config import Config
from .email_layout import email_button
from .email_previews import MAX_CLIP_PREVIEWS, ClipPreview, TaskPreviews
from .email_service import EmailContent, InlineImage, SesEmailService, first_name_for
from .task_completion_email_service import TaskCompletionEmailService

# {name} and {n} are filled in. ``errors`` says what happened and what helps, by the run's error_code.
_TEXTS: dict[str, dict[str, Any]] = {
    "en": {
        "hi": "Hi {name},", "hi_there": "Hi there,",
        "ready": ("Your style is ready", "Your {n} styles are ready"),
        "intro": ("We found one style in your clips. Have a look and save it as a preset.",
                  "We found {n} styles in your clips. Have a look, keep the ones you like and save them as presets."),
        "open": ("See your style", "See your styles"),
        "failed": "We couldn't learn your style this time", "retry": "Back to your clips",
        "errors": {
            "no_styles": "Your clips look too different from each other. A style needs at least 3 clips that look alike, so more clips of the same kind help.",
            "clips_unreadable": "We couldn't read enough of your clips. Try again with the finished videos, as you posted them.",
            "internal": "Something went wrong on our side. Your clips are still there, so you can start again.",
        },
        "sign": "Team SupoClip",
    },
    "es": {
        "hi": "Hola, {name}:", "hi_there": "Hola:",
        "ready": ("Tu estilo está listo", "Tus {n} estilos están listos"),
        "intro": ("Encontramos un estilo en tus clips. Échale un vistazo y guárdalo como preajuste.",
                  "Encontramos {n} estilos en tus clips. Échales un vistazo, quédate con los que te gusten y guárdalos como preajustes."),
        "open": ("Ver tu estilo", "Ver tus estilos"),
        "failed": "Esta vez no pudimos aprender tu estilo", "retry": "Volver a tus clips",
        "errors": {
            "no_styles": "Tus clips son demasiado distintos entre sí. Un estilo necesita al menos 3 clips que se parezcan, así que ayuda añadir más clips del mismo tipo.",
            "clips_unreadable": "No pudimos leer suficientes clips. Inténtalo de nuevo con los videos terminados, tal como los publicaste.",
            "internal": "Algo falló de nuestro lado. Tus clips siguen ahí, así que puedes empezar de nuevo.",
        },
        "sign": "El equipo de SupoClip",
    },
    "pt": {
        "hi": "Olá, {name},", "hi_there": "Olá,",
        "ready": ("Seu estilo está pronto", "Seus {n} estilos estão prontos"),
        "intro": ("Encontramos um estilo nos seus clipes. Dê uma olhada e salve como predefinição.",
                  "Encontramos {n} estilos nos seus clipes. Dê uma olhada, fique com os que gostar e salve como predefinições."),
        "open": ("Ver seu estilo", "Ver seus estilos"),
        "failed": "Desta vez não conseguimos aprender seu estilo", "retry": "Voltar aos seus clipes",
        "errors": {
            "no_styles": "Seus clipes são muito diferentes entre si. Um estilo precisa de pelo menos 3 clipes parecidos, então adicionar mais clipes do mesmo tipo ajuda.",
            "clips_unreadable": "Não conseguimos ler clipes suficientes. Tente de novo com os vídeos finalizados, como você os publicou.",
            "internal": "Algo deu errado do nosso lado. Seus clipes continuam lá, então você pode começar de novo.",
        },
        "sign": "Equipe SupoClip",
    },
    "de": {
        "hi": "Hallo {name},", "hi_there": "Hallo,",
        "ready": ("Dein Stil ist fertig", "Deine {n} Stile sind fertig"),
        "intro": ("Wir haben in deinen Clips einen Stil gefunden. Schau ihn dir an und speichere ihn als Vorlage.",
                  "Wir haben in deinen Clips {n} Stile gefunden. Schau sie dir an, behalte die, die dir gefallen, und speichere sie als Vorlagen."),
        "open": ("Stil ansehen", "Stile ansehen"),
        "failed": "Diesmal konnten wir deinen Stil nicht lernen", "retry": "Zurück zu deinen Clips",
        "errors": {
            "no_styles": "Deine Clips sehen zu unterschiedlich aus. Ein Stil braucht mindestens 3 Clips, die sich ähneln. Mehr Clips derselben Art helfen.",
            "clips_unreadable": "Wir konnten zu wenige deiner Clips lesen. Versuch es noch einmal mit den fertigen Videos, so wie du sie veröffentlicht hast.",
            "internal": "Bei uns ist etwas schiefgelaufen. Deine Clips sind noch da, du kannst also noch einmal starten.",
        },
        "sign": "Dein SupoClip-Team",
    },
    "zh": {
        "hi": "{name}，你好：", "hi_there": "你好：",
        "ready": ("你的风格已准备好", "你的 {n} 种风格已准备好"),
        "intro": ("我们在你的片段中找到了一种风格。看一看，然后把它保存为预设。",
                  "我们在你的片段中找到了 {n} 种风格。看一看，留下喜欢的，并保存为预设。"),
        "open": ("查看你的风格", "查看你的风格"),
        "failed": "这次没能学会你的风格", "retry": "返回你的片段",
        "errors": {
            "no_styles": "你的片段彼此差别太大。一种风格至少需要 3 个外观相近的片段，多添加一些同类片段会有帮助。",
            "clips_unreadable": "能读取的片段太少。请用你发布时的成品视频再试一次。",
            "internal": "我们这边出了问题。你的片段还在，可以重新开始。",
        },
        "sign": "SupoClip 团队",
    },
    "id": {
        "hi": "Hai {name},", "hi_there": "Hai,",
        "ready": ("Gayamu sudah siap", "{n} gayamu sudah siap"),
        "intro": ("Kami menemukan satu gaya di klipmu. Lihat dulu, lalu simpan sebagai preset.",
                  "Kami menemukan {n} gaya di klipmu. Lihat dulu, pilih yang kamu suka, lalu simpan sebagai preset."),
        "open": ("Lihat gayamu", "Lihat gayamu"),
        "failed": "Kali ini kami belum bisa mempelajari gayamu", "retry": "Kembali ke klipmu",
        "errors": {
            "no_styles": "Klipmu terlalu berbeda satu sama lain. Satu gaya butuh minimal 3 klip yang mirip, jadi menambah klip sejenis akan membantu.",
            "clips_unreadable": "Terlalu sedikit klip yang bisa kami baca. Coba lagi dengan video jadi, seperti yang kamu unggah ke publik.",
            "internal": "Ada masalah di pihak kami. Klipmu masih ada, jadi kamu bisa mulai lagi.",
        },
        "sign": "Tim SupoClip",
    },
}


class StyleLearningEmailService:
    def __init__(self, config: Optional[Config] = None):
        self.config = config or Config()
        self.email_service = SesEmailService(self.config)
        self.url = f"{self.config.app_base_url}/learn"

    @property
    def is_configured(self) -> bool:
        return self.email_service.is_configured

    async def send_finished(self, run: Mapping[str, Any], styles: Sequence[ClipPreview], count: int) -> dict:
        """``run`` is what ``claim_email`` returned, ``styles`` a picture and a name for the first few."""
        return await self.email_service.send_email(run["email"], self.build(run, styles, count))

    def build(self, run: Mapping[str, Any], styles: Sequence[ClipPreview], count: int) -> EmailContent:
        texts = _TEXTS.get(run["locale"], _TEXTS["en"])
        name = first_name_for(first_name=run["first_name"], full_name=run["name"], default="")
        hello = texts["hi"].format(name=name) if name else texts["hi_there"]
        previews = TaskPreviews()
        if run["status"] == "ready":
            which = 0 if count == 1 else 1
            subject, intro, link = (texts[key][which].format(n=count) for key in ("ready", "intro", "open"))
            previews = TaskPreviews(clips=tuple(styles[:MAX_CLIP_PREVIEWS]))
        else:
            subject, link = texts["failed"], texts["retry"]
            intro = texts["errors"].get(run["error_code"], texts["errors"]["internal"])
        return EmailContent(
            subject=subject,
            html=(
                f"<p>{escape(hello)}</p><p><strong>{escape(subject)}</strong></p><p>{escape(intro)}</p>"
                + TaskCompletionEmailService._clip_previews_html(previews, self.url)
                + email_button(self.url, link)
                + f"<p>{escape(texts['sign'])}</p>"
            ),
            text="\n\n".join([
                hello, f"{subject}\n{intro}",
                *(["\n".join(f"- {clip.title}" for clip in previews.clips)] if previews.clips else []),
                f"{link}: {self.url}", texts["sign"],
            ]),
            inline_images=tuple(InlineImage(f"clip{i}@supoclip", clip.image) for i, clip in enumerate(previews.clips)),
        )
