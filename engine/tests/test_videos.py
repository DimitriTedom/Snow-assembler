from __future__ import annotations

from pathlib import Path

import pytest

from videos import list_videos, match_scenes_to_videos
from helpers import build_scenes


def _touch(directory: Path, names: list[str]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name in names:
        (directory / name).write_bytes(b"x")
    return directory


def test_list_videos_filters_and_sorts(tmp_path):
    _touch(tmp_path, ["clip_02.mp4", "clip_10.mp4", "clip_01.mp4", "readme.md", "clip_1b.mp4"])
    listed = list_videos(tmp_path)
    assert [path.name for path in listed] == [
        "clip_01.mp4",
        "clip_1b.mp4",
        "clip_02.mp4",
        "clip_10.mp4",
    ]


def test_list_videos_missing_dir_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        list_videos(tmp_path / "nope")


def test_match_scenes_to_videos(tmp_path):
    scenes = build_scenes([1.0, 1.0])
    _touch(tmp_path, ["clip_01.mp4", "clip_02.mp4"])
    result = match_scenes_to_videos(scenes, tmp_path)
    assert len(result.matched) == 2
    assert result.missing == []
    assert result.unused_videos == []


def test_match_scenes_to_videos_missing_reported(tmp_path):
    scenes = build_scenes([1.0, 1.0, 1.0])
    _touch(tmp_path, ["clip_01.mp4"])
    result = match_scenes_to_videos(scenes, tmp_path)
    assert len(result.matched) == 1
    assert [scene.id for scene in result.missing] == [2, 3]
