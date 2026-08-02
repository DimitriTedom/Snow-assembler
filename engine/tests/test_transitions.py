from __future__ import annotations

from transitions import build_transition_profiles


def _count(profiles, mode):
    return sum(1 for profile in profiles if profile.mode == mode)


def test_concrete_mode_repeats():
    profiles = build_transition_profiles(4, transition="crossfade", transition_duration=0.4)
    assert [profile.mode for profile in profiles] == ["crossfade"] * 4
    assert all(profile.duration == 0.4 for profile in profiles)


def test_zero_segments():
    assert build_transition_profiles(0, transition="auto", seed=1) == []


def test_auto_deterministic():
    first = build_transition_profiles(20, transition="auto", seed=4)
    second = build_transition_profiles(20, transition="auto", seed=4)
    assert [profile.to_dict() for profile in first] == [profile.to_dict() for profile in second]


def test_auto_no_immediate_repeat():
    profiles = build_transition_profiles(50, transition="auto", seed=6)
    modes = [profile.mode for profile in profiles]
    for index in range(1, len(modes)):
        assert modes[index] != modes[index - 1]


def test_none_duration_zero():
    profiles = build_transition_profiles(30, transition="auto", seed=2)
    for profile in profiles:
        if profile.mode == "none":
            assert profile.duration == 0.0


def test_hard_bias_prefers_cuts_and_wipes():
    hard = build_transition_profiles(400, transition="auto", seed=11, boundary_tones=[True] * 399)
    soft = build_transition_profiles(400, transition="auto", seed=11, boundary_tones=[False] * 399)
    assert _count(hard, "none") > _count(soft, "none")
    assert _count(hard, "crossfade") < _count(soft, "crossfade")
    assert _count(hard, "wipe_left") > _count(soft, "wipe_left")


def test_hard_cuts_fast_soft_cuts_long():
    hard = build_transition_profiles(200, transition="auto", seed=12, boundary_tones=[True] * 199)
    soft = build_transition_profiles(200, transition="auto", seed=12, boundary_tones=[False] * 199)
    for profile in hard:
        if profile.mode != "none":
            assert profile.duration <= 0.4 + 1e-9
    for profile in soft:
        if profile.mode != "none":
            assert 0.28 - 1e-9 <= profile.duration <= 0.72 + 1e-9


def test_duration_bounds():
    profiles = build_transition_profiles(60, transition="auto", seed=13)
    for profile in profiles:
        if profile.mode != "none":
            assert 0.1 <= profile.duration <= 2.0


def test_to_dict():
    profile = build_transition_profiles(1, transition="crossfade", transition_duration=0.5)[0]
    assert profile.to_dict() == {"mode": "crossfade", "duration": 0.5}
