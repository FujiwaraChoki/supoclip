"""A draft may say where its hand-moved title was standing (``textTransforms.hook.anchor``)."""

import pytest
from pydantic import ValidationError

from src.editor_document import LayerTransform

ANCHOR = {"top": 0.61, "scale": 0.8, "end": 2.4}


def test_the_anchor_is_kept_and_absent_when_there_is_none():
    saved = {"x": 0.1, "y": -0.2, "scale": 1.0, "anchor": ANCHOR}
    assert LayerTransform.model_validate(saved).model_dump() == saved
    older = {"x": 0.1, "y": -0.2, "scale": 1.0}
    assert LayerTransform.model_validate(older).model_dump() == older
    # Without an early end the key stays away too.
    assert LayerTransform.model_validate({"anchor": {"top": 0.5}}).model_dump()["anchor"] == {"top": 0.5, "scale": 1.0}


@pytest.mark.parametrize("anchor", [{"top": 1.5}, {"scale": 1.0}, {"top": 0.5, "left": 0.1}])
def test_a_wrong_anchor_is_refused(anchor):
    with pytest.raises(ValidationError):
        LayerTransform.model_validate({"anchor": anchor})
