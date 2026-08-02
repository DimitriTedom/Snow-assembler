from __future__ import annotations

import shutil
import subprocess

import pytest

from assemble import assemble_image_episode, assemble_video_episode, cleanup_temp_dir
from helpers import (
    build_scenes,
    ffmpeg_available,
    ffprobe_codecs,
    ffprobe_dimensions,
    file_md5,
    make_narration_wav,
    write_png,
)
from images import SceneAsset
from videos import VideoAsset

pytestmark = pytest.mark.skipif(not ffmpeg_available(), reason="ffmpeg not installed")


def _image_assets(durations: list[float], tmp_path):
    assets = []
    for scene in build_scenes(durations):
        path = tmp_path / f"scene_{scene.id:02d}.png"
        write_png(path)
        assets.append(SceneAsset(scene=scene, image_path=path))
    return assets


def _video_assets(durations: list[float], source):
    return [VideoAsset(scene=scene, video_path=source) for scene in build_scenes(durations)]


@pytest.fixture()
def narration(tmp_path):
    return make_narration_wav(tmp_path / "narration.wav", 4.0, quiet=[(1.0, 1.5), (2.5, 3.0)])


@pytest.fixture()
def beat_narration(tmp_path):
    """Speech that turns back on exactly at 1.0s — a hard onset on the cut."""
    return make_narration_wav(tmp_path / "beat.wav", 2.0, quiet=[(0.85, 1.0)])


def _render_image(assets, narration_path, tmp_path, name, **kwargs):
    output = tmp_path / name
    result = assemble_image_episode(
        assets,
        narration_path,
        output,
        width=320,
        height=180,
        fps=25,
        quality="draft",
        **kwargs,
    )
    return output, result


def test_image_episode_render_and_introspection(narration, tmp_path):
    assets = _image_assets([1.0, 1.2, 1.3], tmp_path)
    output, result = _render_image(
        assets, narration, tmp_path, "out.mp4", motion="auto", transition="auto", seed=21
    )
    try:
        assert output.exists() and output.stat().st_size > 1000
        codecs = ffprobe_codecs(output)
        assert codecs.get("video") == "h264"
        assert codecs.get("audio") == "aac"
        assert result.scene_count == 3
        assert len(result.motion_profiles) == 3
        assert len(result.boundary_tones) == 2
        assert len(result.transition_profiles) == 2
        assert result.scene_durations is not None
        assert sum(result.scene_durations) == pytest.approx(
            sum(asset.scene.duration for asset in assets)
        )
    finally:
        cleanup_temp_dir(result.temp_dir)


def test_image_episode_deterministic(narration, tmp_path):
    assets = _image_assets([1.2, 1.2], tmp_path)
    first, first_result = _render_image(
        assets, narration, tmp_path, "a.mp4", motion="auto", transition="auto", seed=5
    )
    second, second_result = _render_image(
        assets, narration, tmp_path, "b.mp4", motion="auto", transition="auto", seed=5
    )
    try:
        assert file_md5(first) == file_md5(second)
    finally:
        cleanup_temp_dir(first_result.temp_dir)
        cleanup_temp_dir(second_result.temp_dir)


def test_probe_and_retime_disabled(narration, tmp_path):
    assets = _image_assets([1.0, 1.0, 1.0], tmp_path)
    output, result = _render_image(
        assets,
        narration,
        tmp_path,
        "plain.mp4",
        motion="auto",
        transition="auto",
        narration_probe=False,
    )
    try:
        assert output.exists()
        assert result.scene_durations is None
        assert result.boundary_tones is None
        for summary in result.motion_profiles:
            assert summary["startFraction"] is None
    finally:
        cleanup_temp_dir(result.temp_dir)


def test_retime_off_skips_probe(narration, tmp_path):
    assets = _image_assets([1.0, 1.0], tmp_path)
    output, result = _render_image(
        assets,
        narration,
        tmp_path,
        "noretime.mp4",
        motion="none",
        transition="none",
        retime=False,
    )
    try:
        assert output.exists()
        assert result.scene_durations is None
        assert result.boundary_tones is None
        assert result.motion_profiles == [None, None]
    finally:
        cleanup_temp_dir(result.temp_dir)


def test_video_episode_render(narration, tmp_path):
    source = tmp_path / "source.mp4"
    ffmpeg = shutil.which("ffmpeg")
    created = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=2:size=320x180:rate=25",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ],
        capture_output=True,
        text=True,
    )
    assert created.returncode == 0, created.stderr

    assets = _video_assets([1.0, 1.0], source)
    output = tmp_path / "video_episode.mp4"
    result = assemble_video_episode(
        assets, narration, output, width=320, height=180, fps=25, quality="draft", seed=7
    )
    try:
        codecs = ffprobe_codecs(output)
        assert codecs.get("video") == "h264"
        assert codecs.get("audio") == "aac"
        assert result.scene_count == 2
        assert len(result.transition_profiles) == 1
    finally:
        cleanup_temp_dir(result.temp_dir)


def test_cut_ahead_leads_beat_boundary(beat_narration, tmp_path):
    assets = _image_assets([1.0, 1.0], tmp_path)
    output, result = _render_image(
        assets,
        beat_narration,
        tmp_path,
        "lead.mp4",
        motion="auto",
        transition="auto",
        retime=False,
        seed=11,
    )
    try:
        assert output.exists()
        assert result.cut_ahead_offsets is not None
        assert len(result.cut_ahead_offsets) == 1
        assert result.cut_ahead_offsets[0] > 0
        assert result.scene_durations is not None
        assert sum(result.scene_durations) == pytest.approx(2.0)
        assert result.scene_durations[0] < 1.0
    finally:
        cleanup_temp_dir(result.temp_dir)


def test_cut_ahead_disabled(beat_narration, tmp_path):
    assets = _image_assets([1.0, 1.0], tmp_path)
    output, result = _render_image(
        assets,
        beat_narration,
        tmp_path,
        "nolead.mp4",
        motion="auto",
        transition="auto",
        retime=False,
        cut_ahead=False,
        seed=11,
    )
    try:
        assert output.exists()
        assert result.cut_ahead_offsets is None
    finally:
        cleanup_temp_dir(result.temp_dir)


def test_cut_ahead_deterministic(beat_narration, tmp_path):
    assets = _image_assets([1.0, 1.0], tmp_path)
    first, first_result = _render_image(
        assets,
        beat_narration,
        tmp_path,
        "lead_a.mp4",
        motion="auto",
        transition="auto",
        retime=False,
        seed=11,
    )
    second, second_result = _render_image(
        assets,
        beat_narration,
        tmp_path,
        "lead_b.mp4",
        motion="auto",
        transition="auto",
        retime=False,
        seed=11,
    )
    try:
        assert file_md5(first) == file_md5(second)
        assert first_result.cut_ahead_offsets == second_result.cut_ahead_offsets
    finally:
        cleanup_temp_dir(first_result.temp_dir)
        cleanup_temp_dir(second_result.temp_dir)


def test_grade_renders_and_changes_output(narration, tmp_path):
    assets = _image_assets([1.0, 1.0], tmp_path)
    plain, plain_result = _render_image(
        assets, narration, tmp_path, "plain_grade.mp4", motion="none", transition="none", seed=13
    )
    graded, graded_result = _render_image(
        assets,
        narration,
        tmp_path,
        "graded.mp4",
        motion="none",
        transition="none",
        seed=13,
        grade=0.6,
    )
    try:
        assert graded.exists() and graded.stat().st_size > 1000
        codecs = ffprobe_codecs(graded)
        assert codecs.get("video") == "h264"
        assert codecs.get("audio") == "aac"
        assert file_md5(plain) != file_md5(graded)
    finally:
        cleanup_temp_dir(plain_result.temp_dir)
        cleanup_temp_dir(graded_result.temp_dir)


def test_grade_deterministic(narration, tmp_path):
    assets = _image_assets([1.2, 1.2], tmp_path)
    first, first_result = _render_image(
        assets,
        narration,
        tmp_path,
        "grade_a.mp4",
        motion="none",
        transition="none",
        seed=5,
        grade=0.8,
    )
    second, second_result = _render_image(
        assets,
        narration,
        tmp_path,
        "grade_b.mp4",
        motion="none",
        transition="none",
        seed=5,
        grade=0.8,
    )
    try:
        assert file_md5(first) == file_md5(second)
    finally:
        cleanup_temp_dir(first_result.temp_dir)
        cleanup_temp_dir(second_result.temp_dir)


def test_letterbox_grows_frame_height(narration, tmp_path):
    assets = _image_assets([1.0, 1.0], tmp_path)
    output, result = _render_image(
        assets,
        narration,
        tmp_path,
        "letterbox.mp4",
        motion="none",
        transition="none",
        seed=13,
        grade=0.0,
        letterbox=True,
    )
    try:
        width, height = ffprobe_dimensions(output)
        assert width == 320
        assert height > 180
    finally:
        cleanup_temp_dir(result.temp_dir)
