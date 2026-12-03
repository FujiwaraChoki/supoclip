"""Descriptions in the creator's template."""

from longcut import describe

SUMMARY = ("O professor Mario Sergio Cortella explica por que ter acesso a dados não significa saber algo de "
           "verdade. Ele discute o impacto da tecnologia.")
CHAPTERS = "00:00 Professor e aluno: uma troca\n03:46 Informação vs Conhecimento\n10:53 Sabedoria e experiência de vida"


LINK = "https://www.youtube.com/watch?v=6WcTa7rAwec"
CREDIT = 'Palestra "Ética e Vergonha na Cara", de Clóvis de Barros Filho, no Seminário de Pauta 2015 do SindpdSP.'


def test_talk_under_creative_commons():
    text = describe.render(
        None, summary=SUMMARY, channel="SindpdSP", link=LINK, timed_link=LINK + "&t=754s",
        chapters=CHAPTERS, socials="Instagram: @eu\nTikTok: @eu",
        hashtags=["SindpdSP", "#Clovis", "etica"], selection=describe.SELECTION_STITCHED, credit=CREDIT,
        license="Creative Commons Atribuição (CC BY)",
    )
    assert text == f"""{SUMMARY}

Trechos selecionados e reorganizados por tema a partir do vídeo original.

{CREDIT}
🎥 Vídeo original: {LINK}
Canal: SindpdSP
Licença: Creative Commons Atribuição (CC BY)

{CHAPTERS}

📲 Minhas redes:
Instagram: @eu
TikTok: @eu

#sindpdsp #clovis #etica"""


def test_podcast_with_permission_has_no_license_line():
    text = describe.render(
        None, summary=SUMMARY, channel="Flow Podcast", link=LINK, selection=describe.SELECTION_CONTINUOUS,
        credit="Entrevista de Mario Sergio Cortella ao Flow Podcast.", permission="auto",
    )
    assert "Licença" not in text
    assert f"""Entrevista de Mario Sergio Cortella ao Flow Podcast.
🎥 Vídeo original: {LINK}
Canal: Flow Podcast
Corte publicado com permissão de Flow Podcast.
Todos os direitos do conteúdo original pertencem a Flow Podcast.""" in text
    assert describe.SELECTION_CONTINUOUS in text


def test_lines_with_missing_values_are_dropped():
    text = describe.render(None, summary=SUMMARY, chapters="", hashtags=[])
    assert text == SUMMARY
    with_link = describe.render(None, summary=SUMMARY, link="https://x.test", hashtags=["a"])
    assert with_link == f"{SUMMARY}\n\n🎥 Vídeo original: https://x.test\n\n#a"


def test_old_default_template_counts_as_default_and_old_style_headings_go():
    assert describe.is_default(describe.PREVIOUS_DEFAULTS[0]) and describe.is_default("")
    old_style = "{resumo}\n\n🎙 Corte do {canal} – assista ao episódio completo:\n👉 {link_trecho}"
    assert describe.render(old_style, summary="R.", channel="X") == "R."


def test_custom_template_and_helpers():
    text = describe.render("{resumo}\n\nFonte: {link}\n\n{redes}", summary="Resumo.", link="https://x.test",
                           socials="📲 Minhas redes:\nX: @eu")
    assert text == "Resumo.\n\nFonte: https://x.test\n\n📲 Minhas redes:\nX: @eu"
    assert describe.hashtag("Ciência & Fé") == "#cienciafe"
    assert describe.chapter_clock(226) == "03:46" and describe.chapter_clock(3723) == "1:02:03"
