"""What is known about the original video."""

from longcut import sourceinfo
from longcut.cli import source_license


def test_license_detection_and_override():
    assert sourceinfo.is_cc_by("Creative Commons Attribution license (reuse allowed)")
    assert sourceinfo.is_cc_by("creativeCommon")
    assert not sourceinfo.is_cc_by("Standard YouTube License") and not sourceinfo.is_cc_by(None)
    assert source_license("auto", "Creative Commons Attribution") == sourceinfo.CC_BY_PT
    assert source_license("auto", "Standard YouTube License") is None
    assert source_license("cc", None) == sourceinfo.CC_BY_PT
    assert source_license("none", "Creative Commons Attribution") is None


def test_prompt_block_and_files_without_details():
    info = sourceinfo.SourceInfo(
        url="https://www.youtube.com/watch?v=6WcTa7rAwec", title="Ética e Vergonha na Cara - Clóvis de Barros",
        channel="SindpdSP", upload_date="20150612", description="Seminário de Pauta 2015" + "x" * 2000,
    )
    block = info.prompt_block()
    assert "Channel: SindpdSP" in block and "Published: 2015-06-12" in block and block.endswith("…")
    assert info.year() == "2015"
    assert sourceinfo.SourceInfo().prompt_block() == ""
    assert sourceinfo.fetch(None).title is None
