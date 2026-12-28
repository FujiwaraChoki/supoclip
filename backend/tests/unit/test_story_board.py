"""The shorts of one video: no moment twice, and no poor one where enough good ones remain."""

import pytest

from src.media.story_board import NOTHING, Board, LeftOut, shared


def test_what_two_shorts_share_counts_from_the_shorter_one():
    assert shared([(0.0, 10.0)], [(5.0, 45.0)]) == pytest.approx(0.5)
    assert shared([(0.0, 10.0)], [(10.0, 20.0)]) == 0.0


def test_a_stretch_belongs_to_the_first_who_shows_it():
    board = Board()
    assert board.claim(0, [(10.0, 30.0)]) == []
    assert board.claim(1, [(12.0, 28.0)]) == [(10.0, 30.0)]
    assert board.claim(1, [(28.0, 50.0)]) == []         # a shared sentence is no copy
    assert board.claim(0, [(11.0, 27.0)]) == []         # its own is never in the way


@pytest.mark.parametrize("mark, others, left_out", [(5, (6, 7, 6), True), (5, (6, 7, 5), False), (4, (5, 6), True), (4, (5, 5), False),
                                                    (4, (5, 5, 4.5), True), (5, (5.2, 5.2, 5.2), False)])
def test_a_poor_short_goes_only_where_enough_good_ones_remain(mark, others, left_out):
    board = Board()

    def cut(index, mark):
        def run():
            board.rate(index, mark)
            return index
        return run

    for index, mark in enumerate((mark, *others)):         # the poor one is the first, and waits for the others
        board.start(index, cut(index, mark))
    if left_out:
        with pytest.raises(LeftOut):
            board.result(0, lambda: None)
    else:
        assert board.result(0, lambda: None) == 0
    assert board.result(1, lambda: None) == 1
    board.close()


def test_a_cut_that_was_not_started_is_made_now():
    assert Board().result(3, lambda: "cut") == "cut"


def test_a_moment_with_nothing_to_tell_is_no_short_either():
    board = Board()

    def nothing():
        board.rate(0, NOTHING)

    def good():
        board.rate(1, 7.0)
        return "cut"
    board.start(0, nothing)
    assert board.result(0, lambda: None) is None      # the only one there is
    board.start(1, good)
    with pytest.raises(LeftOut):
        board.result(0, lambda: None)
    board.close()
