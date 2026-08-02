from __future__ import annotations

import subprocess
import wave

import pytest

from assemble import (
    _music_bed,
    assemble_image_episode,
    assemble_video_episode,
    cleanup_temp_dir,
)
from audio_mix import build_sweeten_graph, generate_synth_bed, sweeten_audio
from helpers import (
    build_scenes,
    ffmpeg_available,
    ffprobe_codecs,
    file_md5,
    make_narration_wav,
    write_png,
)
from images import SceneAsset
from videos import VideoAsset

pytestmark = pytest.mark.skipif(not ffmpeg_available(), reason="ffmpeg not installed")


def _image_assets(durations, tmp_path):
    assets = []
    for scene in build_scenes(durations):
        path = tmp_path / f"scene_{scene.id:02d}.png"
        write_png(path)
        assets.append(SceneAsset(scene=scene, image_path=path))
    return assets


def test_synth_bed_deterministic(tmp_path):
    first = generate_synth_bed(tmp_path / "a.wav", duration=4.0, seed=7)
    second = generate_synth_bed(tmp_path / "b.wav", duration=4.0, seed=7)
    other = generate_synth_bed(tmp_path / "c.wav", duration=4.0, seed=8)
    assert file_md5(first) == file_md5(second)
    assert file_md5(first) != file_md5(other)


def test_synth_bed_wav_properties(tmp_path):
    path = generate_synth_bed(tmp_path / "bed.wav", duration=3.5, seed=1)
    with wave.open(str(path), "rb") as handle:
        assert handle.getnchannels() == 2
        assert handle.getsampwidth() == 2
        assert handle.getframerate() == 44_100
        assert handle.getnframes() / handle.getframerate() == pytest.approx(3.5, abs=0.01)


def test_synth_bed_floors_duration(tmp_path):
    path = generate_synth_bed(tmp_path / "short.wav", duration=0.2, seed=1)
    with wave.open(str(path), "rb") as handle:
        assert handle.getnframes() / handle.getframerate() == pytest.approx(1.0)


def test_sweeten_graph_contains_stages():
    graph, label = build_sweeten_graph(duration=10.0)
    assert label == "[sweet]"
    assert "atrim=0:10.000" in graph
    assert "sidechaincompress=" in graph
    assert "loudnorm=I=-16.0" in graph and "loudnorm=I=-26.0" in graph
    assert "loudnorm=I=-14.0:TP=-1.5" in graph
    assert "highpass=f=80.0" in graph
    assert "aformat=sample_fmts=fltp:channel_layouts=stereo" in graph


def test_sweeten_render_codecs(tmp_path):
    narration = make_narration_wav(tmp_path / "nar.wav", 3.0, speech_level=0.2)
    bed = generate_synth_bed(tmp_path / "bed.wav", duration=3.0, seed=7)
    output = tmp_path / "sweet.wav"
    sweeten_audio("ffmpeg", narration, bed, output, duration=3.0)
    assert output.exists() and output.stat().st_size > 1000
    with wave.open(str(output), "rb") as handle:
        assert handle.getnchannels() == 2
        assert handle.getframerate() == 48_000


def test_sweeten_render_deterministic(tmp_path):
    narration = make_narration_wav(tmp_path / "nar.wav", 3.0, speech_level=0.2)
    bed = generate_synth_bed(tmp_path / "bed.wav", duration=3.0, seed=7)
    first = tmp_path / "a.wav"
    second = tmp_path / "b.wav"
    sweeten_audio("ffmpeg", narration, bed, first, duration=3.0)
    sweeten_audio("ffmpeg", narration, bed, second, duration=3.0)
    assert file_md5(first) == file_md5(second)


def test_music_bed_uses_caller_file(tmp_path):
    narration = make_narration_wav(tmp_path / "nar.wav", 2.0)
    bed = tmp_path / "user.wav"
    generate_synth_bed(bed, duration=2.0, seed=1)
    assert _music_bed(tmp_path, 2.0, music_path=bed, seed=9) == bed


def test_music_bed_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError, match="Music file not found"):
        _music_bed(tmp_path, 2.0, music_path=tmp_path / "nope.wav", seed=9)


def test_sweeten_audio_toggle_and_music_override(tmp_path):
    narration = make_narration_wav(tmp_path / "nar.wav", 3.0, speech_level=0.2)
    assets = _image_assets([1.0, 1.0, 1.0], tmp_path)

    plain_path, plain = _render_image(assets, narration, tmp_path, "plain.mp4", seed=7)
    synth_path, synth = _render_image(
        assets, narration, tmp_path, "synth.mp4", seed=7, sweeten_audio=True
    )
    user_bed = tmp_path / "user.wav"
    generate_synth_bed(user_bed, duration=8.0, seed=99)
    user_path, user = _render_image(
        assets,
        narration,
        tmp_path,
        "user.mp4",
        seed=7,
        sweeten_audio=True,
        music_path=user_bed,
    )
    repeat_path, repeat = _render_image(
        assets,
        narration,
        tmp_path,
        "user2.mp4",
        seed=7,
        sweeten_audio=True,
        music_path=user_bed,
    )
    try:
        codecs = ffprobe_codecs(user_path)
        assert codecs.get("video") == "h264"
        assert codecs.get("audio") == "aac"
        assert file_md5(plain_path) != file_md5(synth_path)
        assert file_md5(synth_path) != file_md5(user_path)
        assert file_md5(user_path) == file_md5(repeat_path)
    finally:
        for result in (plain, synth, user, repeat):
            cleanup_temp_dir(result.temp_dir)


def test_missing_music_file_raises_at_assemble(tmp_path):
    narration = make_narration_wav(tmp_path / "nar.wav", 2.0)
    assets = _image_assets([1.0, 1.0], tmp_path)
    with pytest.raises(FileNotFoundError, match="Music file not found"):
        assemble_image_episode(
            assets,
            narration,
            tmp_path / "out.mp4",
            width=320,
            height=180,
            fps=25,
            quality="draft",
            seed=7,
            sweeten_audio=True,
            music_path=tmp_path / "missing.wav",
        )


def test_video_episode_sweetened(tmp_path):
    source = tmp_path / "source.mp4"
    ffmpeg = subprocess.run(
        [
            "ffmpeg",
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
    assert ffmpeg.returncode == 0, ffmpeg.stderr
    narration = make_narration_wav(tmp_path / "nar.wav", 2.0, speech_level=0.2)
    assets = [VideoAsset(scene=scene, video_path=source) for scene in build_scenes([1.0, 1.0])]
    output = tmp_path / "video_sweet.mp4"
    result = assemble_video_episode(
        assets,
        narration,
        output,
        width=320,
        height=180,
        fps=25,
        quality="draft",
        seed=7,
        sweeten_audio=True,
    )
    try:
        codecs = ffprobe_codecs(output)
        assert codecs.get("video") == "h264"
        assert codecs.get("audio") == "aac"
    finally:
        cleanup_temp_dir(result.temp_dir)


def _render_image(assets, narration, tmp_path, name, **kwargs):
    output = tmp_path / name
    result = assemble_image_episode(
        assets,
        narration,
        output,
        width=320,
        height=180,
        fps=25,
        quality="draft",
        **kwargs,
    )
    return output, result
