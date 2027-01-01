from src.media.ffmpeg import clamp_even, round_to_even

def test_round_to_even_keeps_even_numbers():
    assert round_to_even(8) == 8
    assert round_to_even(0) == 0

def test_round_to_even_moves_odd_numbers_down():
    assert round_to_even(7) == 6
    assert round_to_even(1) == 0
    
def test_clamp_even_limits_to_maximum():
    assert clamp_even(50, 0, 20) == 20

def test_clamp_even_limits_to_minimum():
    assert clamp_even(-5, 0, 20) == 0

def test_clamp_even_when_maximum_is_below_minimum():
    assert clamp_even(10, 30, 20) == 30