from __future__ import annotations

import pytest

from audio import probe_narration
from helpers import ffmpeg_available, make_narration_wav, probe_from_rms


def test_energy_at_clamps_bounds():
    probe = probe_from_rms([0.1, 0.2, 0.3])
    assert probe.energy_at(0.0) == 0.1
    assert probe.energy_at(999.0) == 0.3
    assert probe.energy_at(-5.0) == 0.1


def test_emphasis_in_silent_returns_mid():
    probe = probe_from_rms([0.0] * 20)
    assert probe.emphasis_in(0.2, 0.6) == 0.5


def test_emphasis_in_flat_returns_mid():
    probe = probe_from_rms([0.4] * 20)
    assert probe.emphasis_in(0.2, 0.6) == 0.5


def test_emphasis_in_reversed_window_returns_mid():
    probe = probe_from_rms([0.1] * 20)
    assert probe.emphasis_in(0.6, 0.2) == 0.5


def test_emphasis_in_mid_spike():
    rms = [0.0] * 12
    rms[6] = 0.9
    probe = probe_from_rms(rms)
    assert probe.emphasis_in(0.15, 0.45) == pytest.approx(1 / 3, abs=0.01)


def test_boundary_tone_onset_true():
    rms = [0.01] * 25
    rms[22] = rms[23] = rms[24] = 0.3
    probe = probe_from_rms(rms)
    assert probe.boundary_tone(1.0, 1.2) is True


def test_boundary_tone_silence_false():
    probe = probe_from_rms([0.0] * 25)
    assert probe.boundary_tone(1.0, 1.2) is False


def test_retimed_boundaries_snaps_to_pause():
    rms = [0.2] * 200
    for index in range(68, 73):
        rms[index] = 0.0
    for index in range(128, 133):
        rms[index] = 0.0
    probe = probe_from_rms(rms, duration=10.0)
    retimed, snapped = probe.retimed_boundaries([3.3, 6.6], end=10.0)
    assert snapped == [True, True]
    assert retimed[0] == pytest.approx(3.5)
    assert retimed[1] == pytest.approx(6.5)


def test_retimed_boundaries_mid_speech_unchanged():
    probe = probe_from_rms([0.2] * 200, duration=10.0)
    retimed, snapped = probe.retimed_boundaries([3.3, 6.6], end=10.0)
    assert retimed == [3.3, 6.6]
    assert snapped == [False, False]


def test_retimed_boundaries_preserve_total():
    rms = [0.2] * 200
    for index in range(68, 73):
        rms[index] = 0.0
    for index in range(128, 133):
        rms[index] = 0.0
    probe = probe_from_rms(rms, duration=10.0)
    retimed, _ = probe.retimed_boundaries([3.3, 6.6], end=10.0)
    positions = retimed + [10.0]
    assert positions[0] == pytest.approx(3.5)
    assert positions[1] - positions[0] == pytest.approx(3.0)
    total = positions[0] + (positions[1] - positions[0]) + (10.0 - positions[1])
    assert total == pytest.approx(10.0)


def test_retimed_boundaries_clamps_end():
    probe = probe_from_rms([0.2] * 200, duration=10.0)
    retimed, snapped = probe.retimed_boundaries([9.8], end=10.0)
    assert retimed == [9.5]
    assert snapped == [False]


@pytest.mark.skipif(not ffmpeg_available(), reason="ffmpeg not installed")
def test_probe_narration_decodes_wav(tmp_path):
    wav = make_narration_wav(tmp_path / "narration.wav", 4.0, quiet=[(1.0, 1.5), (2.5, 3.0)])
    probe = probe_narration(wav)
    assert probe.duration == pytest.approx(4.0, abs=0.1)
    assert probe.window_count == 80
    assert probe.energy_at(0.5) > 0.1
    assert probe.energy_at(1.25) < 0.01
    assert probe.energy_at(2.75) < 0.01


@pytest.mark.skipif(not ffmpeg_available(), reason="ffmpeg not installed")
def test_probe_narration_bad_file_raises(tmp_path):
    bogus = tmp_path / "bogus.mp3"
    bogus.write_bytes(b"not audio")
    with pytest.raises(RuntimeError):
        probe_narration(bogus)
