from __future__ import annotations

from pathlib import Path

import pytest

from assemble import _CUT_AHEAD_MIN, _apply_cut_ahead, _cut_ahead_boundaries
from helpers import build_scenes, probe_from_rms
from images import SceneAsset


def _assets(durations: list[float]) -> list[SceneAsset]:
    return [
        SceneAsset(scene=scene, image_path=Path(f"/fake/scene_{scene.id:02d}.png"))
        for scene in build_scenes(durations)
    ]


def test_cut_ahead_deterministic_and_beat_only():
    base = [1.0, 2.0, 3.0]
    tones = [True, False, True]
    snapped = [False, False, False]
    first = _cut_ahead_boundaries(base, total=4.0, boundary_tones=tones, snapped=snapped, seed=7)
    second = _cut_ahead_boundaries(base, total=4.0, boundary_tones=tones, snapped=snapped, seed=7)
    assert first == second

    shifted, offsets = first
    assert offsets[0] > 0
    assert offsets[1] == 0
    assert offsets[2] > 0
    assert shifted[0] < base[0]
    assert shifted[1] == base[1]
    assert shifted[2] < base[2]
    for offset in offsets:
        assert offset == 0 or _CUT_AHEAD_MIN <= offset <= 0.35


def test_snapped_boundaries_stay_put():
    base = [1.0, 2.0]
    shifted, offsets = _cut_ahead_boundaries(
        base,
        total=3.0,
        boundary_tones=[True, True],
        snapped=[True, True],
        seed=3,
    )
    assert shifted == base
    assert offsets == [0.0, 0.0]


def test_no_probe_means_no_leads():
    base = [1.0, 2.0]
    shifted, offsets = _cut_ahead_boundaries(
        base, total=3.0, boundary_tones=None, snapped=None, seed=3
    )
    assert shifted == base
    assert offsets == [0.0, 0.0]


def test_min_hold_respected():
    base = [0.6, 1.2]
    shifted, offsets = _cut_ahead_boundaries(
        base,
        total=1.8,
        boundary_tones=[True, False],
        snapped=[False, False],
        seed=1,
    )
    assert shifted[0] >= 0.5 - 1e-9
    assert offsets[0] == pytest.approx(0.6 - shifted[0])


def test_apply_cut_ahead_shifts_durations_and_keeps_total():
    assets = _assets([1.0, 1.0, 1.0])
    probe = probe_from_rms([0.3] * 60)
    durations, offsets = _apply_cut_ahead(
        probe,
        assets,
        effective_durations=None,
        boundary_tones=[True, False],
        snapped=[False, False],
        cut_ahead=True,
        seed=5,
        total=3.0,
        cut_ahead_max=0.35,
    )
    assert offsets is not None
    assert offsets[0] > 0
    assert offsets[1] == 0
    assert durations is not None
    assert len(durations) == 3
    assert sum(durations) == pytest.approx(3.0)
    assert durations[0] < 1.0
    assert durations[1] > 1.0


def test_apply_cut_ahead_requires_probe_and_flag():
    assets = _assets([1.0, 1.0])
    probe = probe_from_rms([0.3] * 40)

    no_probe = _apply_cut_ahead(
        None,
        assets,
        effective_durations=None,
        boundary_tones=[True],
        snapped=[False],
        cut_ahead=True,
        seed=5,
        total=2.0,
        cut_ahead_max=0.35,
    )
    assert no_probe == (None, None)

    flag_off = _apply_cut_ahead(
        probe,
        assets,
        effective_durations=None,
        boundary_tones=[True],
        snapped=[False],
        cut_ahead=False,
        seed=5,
        total=2.0,
        cut_ahead_max=0.35,
    )
    assert flag_off == (None, None)


def test_apply_cut_ahead_no_eligible_beats_is_noop():
    assets = _assets([1.0, 1.0, 1.0])
    probe = probe_from_rms([0.3] * 60)
    durations, offsets = _apply_cut_ahead(
        probe,
        assets,
        effective_durations=None,
        boundary_tones=[False, False],
        snapped=[False, False],
        cut_ahead=True,
        seed=5,
        total=3.0,
        cut_ahead_max=0.35,
    )
    assert durations is None
    assert offsets is None
