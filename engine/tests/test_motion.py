from __future__ import annotations

import pytest

from motion import MotionProfile, build_motion_filter, generate_motion_profiles


def _summaries(profiles):
    return [profile.to_dict() if profile else None for profile in profiles]


def test_none_mode():
    assert generate_motion_profiles(5, mode="none", seed=1) == [None] * 5


def test_ken_burns_uniform():
    profiles = generate_motion_profiles(3, mode="ken_burns", seed=1)
    expected = {
        "kind": "zoom_in",
        "amount": 1.08,
        "startFraction": None,
        "peakFraction": None,
    }
    assert _summaries(profiles) == [expected] * 3


def test_zero_scenes():
    assert generate_motion_profiles(0, seed=1) == []


def test_auto_deterministic():
    first = generate_motion_profiles(24, mode="auto", seed=7, intensity=1.0)
    second = generate_motion_profiles(24, mode="auto", seed=7, intensity=1.0)
    assert _summaries(first) == _summaries(second)


def test_auto_different_seeds_differ():
    first = _summaries(generate_motion_profiles(40, mode="auto", seed=1))
    second = _summaries(generate_motion_profiles(40, mode="auto", seed=2))
    assert first != second


def test_auto_no_immediate_repeat():
    profiles = generate_motion_profiles(60, mode="auto", seed=3)
    kinds = [profile.kind for profile in profiles]
    for index in range(1, len(kinds)):
        assert kinds[index] != kinds[index - 1]


def test_auto_emphasis_lands_on_peak():
    emphases = [0.05, 0.5, 0.9]
    durations = [4.0, 4.0, 4.0]
    profiles = generate_motion_profiles(
        3, mode="auto", seed=5, emphases=emphases, scene_durations=durations
    )
    for profile, emphasis in zip(profiles, emphases):
        assert profile.peak_fraction == pytest.approx(emphasis)
        assert profile.start_fraction is not None
        assert profile.start_fraction <= profile.peak_fraction


def test_auto_no_emphasis_is_uniform():
    profiles = generate_motion_profiles(4, mode="auto", seed=5)
    for profile in profiles:
        assert profile.start_fraction is None
        assert profile.peak_fraction is None


def test_amount_clamped_by_intensity():
    profiles = generate_motion_profiles(30, mode="auto", seed=9, intensity=3.0)
    for profile in profiles:
        if profile.kind == "rotate":
            assert 0.1 <= profile.amount <= 3.0
        else:
            assert 1.0 <= profile.amount <= 1.5


def test_rotate_amount_clamped():
    profile = MotionProfile(kind="rotate", amount=9.0)
    assert profile.amount == 3.0


def test_to_dict_keys():
    profile = MotionProfile(kind="zoom_in", amount=1.12, start_fraction=0.2, peak_fraction=0.6)
    assert profile.to_dict() == {
        "kind": "zoom_in",
        "amount": 1.12,
        "startFraction": 0.2,
        "peakFraction": 0.6,
    }


def test_build_motion_filter_static():
    vf = build_motion_filter(320, 180, None, 2.0, 25)
    assert "scale=" in vf and "pad=" in vf


def test_build_motion_filter_zoom():
    profile = MotionProfile(kind="zoom_in", amount=1.1)
    vf = build_motion_filter(320, 180, profile, 2.0, 25)
    assert "zoompan=" in vf and "min(zoom+" in vf


def test_build_motion_filter_pan_uses_cover():
    profile = MotionProfile(kind="pan_left", amount=1.15)
    vf = build_motion_filter(320, 180, profile, 2.0, 25)
    assert "force_original_aspect_ratio=increase" in vf


def test_build_motion_filter_rotate():
    profile = MotionProfile(kind="rotate", amount=2.0)
    vf = build_motion_filter(320, 180, profile, 2.0, 25)
    assert "rotate=" in vf and "crop=" in vf
