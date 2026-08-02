from __future__ import annotations

import pytest

from assemble import (
    _build_overlay_plan,
    assemble_image_episode,
    build_overlay_graph,
    escape_drawtext,
    image_to_clip,
    resolve_font_file,
)
from helpers import (
    build_scenes,
    ffmpeg_available,
    ffprobe_dimensions,
    file_md5,
    make_narration_wav,
    write_png,
)
from images import SceneAsset

pytestmark = pytest.mark.skipif(not ffmpeg_available(), reason="ffmpeg not installed")


def test_escape_drawtext_escapes_percent_and_quote():
    assert escape_drawtext("100% done") == "100%% done"
    assert escape_drawtext("it's") == "it'\\''s"
    assert escape_drawtext("50% o'clock") == "50%% o'\\''clock"


def test_overlay_graph_none_when_inactive():
    assert build_overlay_graph(320, 180, "scale=320:180", b_roll=None, text=None, font="f") is None


def test_overlay_graph_pip_only():
    graph, label = build_overlay_graph(
        320, 180, "scale=320:180", b_roll=__import__("pathlib").Path("br.png"), text=None, font="f"
    )
    assert label == "[v1]"
    assert "overlay=x=W-w-16:y=H-h-16:shortest=1" in graph
    assert "[0:v]scale=320:180[v0]" in graph
    assert "[1:v]scale=80:-2,format=yuv420p[br]" in graph


def test_overlay_graph_text_skipped_without_font():
    graph, label = build_overlay_graph(
        320, 180, "scale=320:180", b_roll=None, text="Hi", font=None
    )
    assert label == "[v0]"
    assert "drawtext" not in graph


def test_overlay_graph_text_and_pip_chain():
    graph, label = build_overlay_graph(
        320, 180, "scale=320:180", b_roll=__import__("pathlib").Path("br.png"), text="Hi", font="f"
    )
    assert label == "[v2]"
    assert "overlay=" in graph
    assert "drawtext=fontfile=f:" in graph
    assert "enable='gte(t,0.6)'" in graph


def test_overlay_plan_deterministic_and_shape():
    from dataclasses import replace

    scenes = build_scenes([1.0, 1.0, 1.0, 1.0, 1.0])
    scenes = [replace(scene, text=f"Scene {scene.id}") for scene in scenes]
    assets = [
        SceneAsset(scene=scene, image_path=__import__("pathlib").Path(f"{scene.id}.png"))
        for scene in scenes
    ]
    b_roll = [__import__("pathlib").Path("a.png"), __import__("pathlib").Path("b.png")]
    first = _build_overlay_plan(
        assets, b_roll=True, overlay_text=True, b_roll_images=b_roll, seed=7, font="f"
    )
    second = _build_overlay_plan(
        assets, b_roll=True, overlay_text=True, b_roll_images=b_roll, seed=7, font="f"
    )
    assert first[0] == second[0]
    overlays, b_profiles, t_profiles = first
    assert len(overlays) == len(assets)
    assert overlays[0].b_roll is None and overlays[-1].b_roll is None
    assert b_profiles is not None and len(b_profiles) == len(assets)
    assert sum(p is not None for p in b_profiles) == 3
    assert t_profiles is not None and len(t_profiles) == len(assets)


def test_overlay_plan_disabled_leaves_none():
    scenes = build_scenes([1.0, 1.0])
    assets = [
        SceneAsset(scene=scene, image_path=__import__("pathlib").Path(f"{scene.id}.png"))
        for scene in scenes
    ]
    overlays, b_profiles, t_profiles = _build_overlay_plan(
        assets, b_roll=False, overlay_text=False, b_roll_images=None, seed=1, font="f"
    )
    assert b_profiles is None and t_profiles is None
    assert not any(o.active for o in overlays)


def test_resolve_font_file_detects_system_font(tmp_path):
    candidate = tmp_path / "MyFont.ttf"
    candidate.write_bytes(b"fake")
    import assemble as module

    original = module._FONT_CANDIDATES
    module._FONT_CANDIDATES = [str(candidate)]
    try:
        assert resolve_font_file() == str(candidate)
    finally:
        module._FONT_CANDIDATES = original


def test_image_clip_renders_pip_and_lower_third(tmp_path):
    scene = build_scenes([1.0])[0]
    asset = SceneAsset(scene=scene, image_path=tmp_path / "main.png")
    write_png(asset.image_path, width=320, height=180)
    b_roll = tmp_path / "broll.png"
    write_png(b_roll, width=200, height=120, rgb=(220, 60, 60))
    font = resolve_font_file()
    output = tmp_path / "clip.mp4"
    image_to_clip(
        "ffmpeg",
        asset,
        output,
        width=320,
        height=180,
        fps=25,
        quality="draft",
        duration=1.0,
        b_roll=b_roll,
        text="Intro scene",
        font=font,
    )
    assert output.exists() and output.stat().st_size > 1000
    assert ffprobe_dimensions(output) == (320, 180)


def test_image_clip_pip_only_without_font(tmp_path):
    scene = build_scenes([1.0])[0]
    asset = SceneAsset(scene=scene, image_path=tmp_path / "main.png")
    write_png(asset.image_path, width=320, height=180)
    b_roll = tmp_path / "broll.png"
    write_png(b_roll, width=200, height=120)
    output = tmp_path / "clip.mp4"
    image_to_clip(
        "ffmpeg",
        asset,
        output,
        width=320,
        height=180,
        fps=25,
        quality="draft",
        duration=1.0,
        b_roll=b_roll,
        text=None,
        font=None,
    )
    assert output.exists() and output.stat().st_size > 1000
    assert ffprobe_dimensions(output) == (320, 180)


def _image_assets(durations, tmp_path):
    from dataclasses import replace

    assets = []
    for scene in build_scenes(durations):
        scene = replace(scene, text=f"Scene {scene.id}")
        path = tmp_path / f"scene_{scene.id:02d}.png"
        write_png(path)
        assets.append(SceneAsset(scene=scene, image_path=path))
    return assets


def test_episode_render_with_broll_and_text(tmp_path):
    narration = make_narration_wav(tmp_path / "narration.wav", 5.0)
    b_roll = [tmp_path / "br1.png", tmp_path / "br2.png"]
    for path in b_roll:
        write_png(path, width=200, height=120)
    assets = _image_assets([1.0, 1.0, 1.0, 1.0, 1.0], tmp_path)
    first, first_result = _render_episode(tmp_path, "a.mp4", assets, narration, b_roll)
    second, second_result = _render_episode(tmp_path, "b.mp4", assets, narration, b_roll)
    try:
        assert first_result.b_roll_profiles is not None
        assert any(p is not None for p in first_result.b_roll_profiles)
        assert first_result.text_overlays is not None
        assert all(t is not None for t in first_result.text_overlays)
        assert first_result.b_roll_profiles == second_result.b_roll_profiles
        assert first_result.text_overlays == second_result.text_overlays
        assert file_md5(first) == file_md5(second)
    finally:
        for path in (first, second):
            path.unlink(missing_ok=True)


def _render_episode(tmp_path, name, assets, narration, b_roll):
    output = tmp_path / name
    result = assemble_image_episode(
        assets,
        narration,
        output,
        width=320,
        height=180,
        fps=25,
        quality="draft",
        seed=7,
        b_roll=True,
        b_roll_images=b_roll,
        overlay_text=True,
    )
    return output, result
