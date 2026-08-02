from __future__ import annotations

from pathlib import Path

import pytest

from images import list_images, looks_timestamp_named, match_scenes_to_images
from scenes import AssemblerScene
from helpers import build_scenes


def _touch(directory: Path, names: list[str]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name in names:
        (directory / name).write_bytes(b"x")
    return directory


def test_list_images_filters_and_sorts(tmp_path):
    _touch(tmp_path, ["b.png", "A.PNG", "note.txt", "clip.jpg", "data.webp", "x.bmp"])
    listed = list_images(tmp_path)
    assert [path.name for path in listed] == [
        "A.PNG",
        "b.png",
        "clip.jpg",
        "data.webp",
        "x.bmp",
    ]


def test_list_images_missing_dir_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        list_images(tmp_path / "nope")


def test_no_images_raises(tmp_path):
    _touch(tmp_path, [])
    with pytest.raises(FileNotFoundError):
        match_scenes_to_images([], tmp_path)


def test_looks_timestamp_named():
    timestamped = [Path("2024_0101_001.png"), Path("2024_0102_002.png"), Path("2024_0103_003.png")]
    assert looks_timestamp_named(timestamped) is True
    assert looks_timestamp_named([Path("scene_01.png"), Path("scene_02.png")]) is False


def test_match_by_timestamp(tmp_path):
    scenes = [
        AssemblerScene(id=1, start=0.0, end=2.0, duration=2.0, text="", match_key="0102"),
        AssemblerScene(id=2, start=62.0, end=64.0, duration=2.0, text="", match_key="0301"),
    ]
    _touch(tmp_path, ["0102_take.png", "0301_wide.png", "9999_extra.png"])
    result = match_scenes_to_images(scenes, tmp_path, naming="auto")
    assert [asset.scene.id for asset in result.matched] == [1, 2]
    assert result.missing == []
    assert [path.name for path in result.unused_images] == ["9999_extra.png"]


def test_match_by_sequence(tmp_path):
    scenes = build_scenes([1.0, 1.0, 1.0, 1.0])
    _touch(tmp_path, ["scene_01.png", "scene_02.png", "scene_03.png"])
    result = match_scenes_to_images(scenes, tmp_path, naming="sequential")
    assert len(result.matched) == 3
    assert len(result.missing) == 1
    assert result.missing[0].id == 4
    assert result.unused_images == []


def test_match_sequence_positional_fallback(tmp_path):
    scenes = build_scenes([1.0, 1.0])
    _touch(tmp_path, ["pic_01.png", "pic_02.png"])
    result = match_scenes_to_images(scenes, tmp_path, naming="sequential")
    assert [asset.image_path.name for asset in result.matched] == [
        "pic_01.png",
        "pic_02.png",
    ]
