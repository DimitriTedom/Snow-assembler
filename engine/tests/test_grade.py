from __future__ import annotations

from assemble import build_grade_filter


def test_grade_zero_and_no_letterbox_is_empty():
    assert build_grade_filter(1280, 720, grade=0.0, letterbox=False) == ""
    assert build_grade_filter(1280, 720) == ""


def test_grade_builds_vignette_eq_and_seeded_grain():
    chain = build_grade_filter(1280, 720, grade=0.6, seed=42)
    assert chain.startswith("eq=contrast=")
    assert "vignette=angle=" in chain
    assert "saturation=" in chain
    assert "noise=alls=6:allf=t:all_seed=42" in chain


def test_grain_scales_with_grade_and_omits_seed_when_unseeded():
    chain = build_grade_filter(1280, 720, grade=0.2)
    assert "noise=alls=2:allf=t" in chain
    assert "all_seed=" not in chain
    chain_high = build_grade_filter(1280, 720, grade=1.0, seed=7)
    assert "noise=alls=10:allf=t:all_seed=7" in chain_high


def test_grain_clamped_to_floor():
    chain = build_grade_filter(1280, 720, grade=0.05, seed=1)
    assert "noise=alls=1:allf=t" in chain


def test_letterbox_pads_to_25_percent_taller_frame():
    chain = build_grade_filter(1280, 720, grade=0.0, letterbox=True)
    assert chain == "pad=w=1280:h=900:x=0:y=90:color=black"

    with_grade = build_grade_filter(320, 180, grade=0.5, letterbox=True)
    assert "pad=w=320:h=224:x=0:y=22:color=black" in with_grade


def test_letterbox_bar_never_zero():
    chain = build_grade_filter(640, 360, grade=0.0, letterbox=True)
    assert "h=450" in chain


def test_filters_order_is_eq_vignette_grain_pad():
    chain = build_grade_filter(320, 180, grade=0.6, letterbox=True, seed=3)
    assert chain.index("eq=") < chain.index("vignette=")
    assert chain.index("vignette=") < chain.index("noise=")
    assert chain.index("noise=") < chain.index("pad=")