from __future__ import annotations

import json

import pytest

from scenes import (
    detect_scene_source,
    format_match_key,
    load_scenes_json,
    normalize_scenes_payload,
    parse_timestamp,
)


def test_parse_timestamp_variants():
    assert parse_timestamp(3.5) == 3.5
    assert parse_timestamp(90) == 90.0
    assert parse_timestamp("3.5") == 3.5
    assert parse_timestamp("01:30.5") == 90.5
    assert parse_timestamp("1:00:01.25") == 3601.25


def test_parse_timestamp_invalid():
    for bad in ["", "1:2:3:4", "abc"]:
        with pytest.raises(ValueError):
            parse_timestamp(bad)


def test_format_match_key():
    assert format_match_key(0) == "0000"
    assert format_match_key(3.3) == "0003"
    assert format_match_key(59.9) == "0100"
    assert format_match_key(65.4) == "0105"


def test_detect_source_timeline():
    assert detect_scene_source({"timeline": []}) == "timeline"


def test_detect_source_snow():
    assert detect_scene_source({"scenes": []}) == "snow_transcriber"
    assert detect_scene_source({"agentJson": {"scenes": []}}) == "snow_transcriber"


def test_normalize_timeline():
    payload = {
        "timeline": [
            {"start_time": "00:00", "end_time": "00:02.5", "narration": " hello "}
        ]
    }
    scenes = normalize_scenes_payload(payload)
    assert len(scenes) == 1
    scene = scenes[0]
    assert scene.id == 1
    assert scene.start == 0.0
    assert scene.end == 2.5
    assert scene.duration == 2.5
    assert scene.text == "hello"
    assert scene.match_key == "0000"


def test_normalize_timeline_raises_non_positive():
    payload = {"timeline": [{"start_time": "00:05", "end_time": "00:04"}]}
    with pytest.raises(ValueError):
        normalize_scenes_payload(payload)


def test_normalize_snow_transcriber():
    payload = {
        "scenes": [{"id": 7, "start": 1.25, "end": 3.25, "duration": 2.0, "text": "x"}]
    }
    scenes = normalize_scenes_payload(payload)
    assert scenes[0].id == 7
    assert scenes[0].match_key == "0001"
    assert scenes[0].duration == 2.0


def test_load_scenes_json_utf8(tmp_path):
    payload = {
        "timeline": [{"start_time": "00:01", "end_time": "00:03", "narration": "äöü"}]
    }
    path = tmp_path / "scenes.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    scenes, source, raw = load_scenes_json(path)
    assert source == "timeline"
    assert raw == payload
    assert scenes[0].text == "äöü"


def test_unsupported_payload_raises():
    with pytest.raises(ValueError):
        normalize_scenes_payload({"foo": 1})
