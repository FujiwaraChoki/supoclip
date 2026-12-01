"""LongCut: long 16:9 cuts from a long video, built on SupoClip's pipeline."""

# Hard ceiling for one cut, in minutes. The CLI refuses a larger --max.
MAX_CUT_MINUTES = 20.0
