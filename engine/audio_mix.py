"""Audio sweetening: seeded synth bed, sidechain ducking, loudnorm, high-pass.

The bed music is a pure function of the seed (stdlib-only WAV synthesis), so a
same-seed render still produces a byte-identical mix. When a real music file is
supplied it is used instead, loop-trimmed to the narration length.
"""

from __future__ import annotations

import array
import math
import random
import wave
from pathlib import Path

from ffmpeg_util import run_command

SAMPLE_RATE = 44_100

MIX_LUFS = -14.0
NARRATION_LUFS = -16.0
BED_LUFS = -26.0
TRUE_PEAK = -1.5
LRA = 11.0

DUCK_THRESHOLD = 0.05
DUCK_RATIO = 8.0
DUCK_ATTACK_MS = 40
DUCK_RELEASE_MS = 400

HIGH_PASS_FREQ = 80.0

_PROGRESSION = [
    (57, 60, 64),  # Am
    (53, 57, 60),  # F
    (48, 52, 55),  # C
    (55, 59, 62),  # G
]


def _freq(midi: int) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def _envelope(k: int, n_samples: int, attack: float, release: float, sample_rate: int) -> float:
    t = k / sample_rate
    if t < attack:
        x = t / attack
        return x * x * (3 - 2 * x)
    t_end = n_samples / sample_rate
    if t > t_end - release:
        x = (t_end - t) / release
        return x * x * (3 - 2 * x)
    return 1.0


def _render_note(
    buf: array.array,
    freq: float,
    n_samples: int,
    attack: float,
    release: float,
    sample_rate: int,
    amplitude: float,
) -> None:
    table_len = max(2, int(round(sample_rate / freq)))
    table = [math.sin(2.0 * math.pi * k / table_len) for k in range(table_len)]
    scale = amplitude * 32767.0
    for k in range(n_samples):
        buf[k] += int(scale * _envelope(k, n_samples, attack, release, sample_rate) * table[k % table_len])


def _render_chord(
    chord: tuple[int, int, int],
    left: array.array,
    right: array.array,
    n_samples: int,
    attack: float,
    release: float,
    sample_rate: int,
    detune: float,
    rng: random.Random,
) -> None:
    for note in chord:
        amp = rng.uniform(0.10, 0.13)
        _render_note(left, _freq(note), n_samples, attack, release, sample_rate, amp)
        _render_note(
            right,
            _freq(note) * (1.0 + detune),
            n_samples,
            attack,
            release,
            sample_rate,
            amp * 0.85,
        )
    for low, high in ((-1, 12), (0, 7)):  # warmth: a low fifth below the chord
        freq = _freq(chord[0] + low - 12)
        _render_note(left, freq, n_samples, attack, release, sample_rate, 0.06)
        _render_note(right, freq * (1.0 + detune), n_samples, attack, release, sample_rate, 0.06)


def generate_synth_bed(
    path: Path,
    *,
    duration: float,
    sample_rate: int = SAMPLE_RATE,
    seed: int | None = None,
) -> Path:
    """Write a seeded ambient pad WAV (stereo 16-bit) for the background bed."""
    duration = max(1.0, duration)
    rng = random.Random(seed)
    chord_seconds = duration / len(_PROGRESSION)
    attack = min(0.9, chord_seconds * 0.22)
    release = min(1.4, chord_seconds * 0.35)
    detune = rng.uniform(0.002, 0.004)

    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        for chord_index, chord in enumerate(_PROGRESSION):
            n_samples = int(chord_seconds * sample_rate)
            left = array.array("i", bytes(n_samples * 4))
            right = array.array("i", bytes(n_samples * 4))
            _render_chord(chord, left, right, n_samples, attack, release, sample_rate, detune, rng)
            frames = array.array("h", bytes(n_samples * 4))
            for k in range(n_samples):
                frames[k * 2] = min(32767, max(-32768, int(left[k])))
                frames[k * 2 + 1] = min(32767, max(-32768, int(right[k])))
            handle.writeframes(frames.tobytes())
    return path


def build_sweeten_graph(
    *,
    duration: float,
    narration_lufs: float = NARRATION_LUFS,
    bed_lufs: float = BED_LUFS,
    mix_lufs: float = MIX_LUFS,
    true_peak: float = TRUE_PEAK,
    lra: float = LRA,
    duck_threshold: float = DUCK_THRESHOLD,
    duck_ratio: float = DUCK_RATIO,
    duck_attack_ms: float = DUCK_ATTACK_MS,
    duck_release_ms: float = DUCK_RELEASE_MS,
    high_pass_freq: float = HIGH_PASS_FREQ,
) -> tuple[str, str]:
    """Return ``(filter_complex, map_label)`` for the sweetened mix.

    Order: normalize narration and bed separately, duck the bed with the
    narration as sidechain, mix both, then loudnorm the result to the final
    target and high-pass it.
    """
    graph = (
        "[0:a]aformat=sample_fmts=fltp:channel_layouts=stereo,"
        f"loudnorm=I={narration_lufs:.1f}:TP=-2:LRA={lra:.1f}:linear=true[nar];"
        f"[1:a]atrim=0:{duration:.3f},asetpts=PTS-STARTPTS,"
        "aformat=sample_fmts=fltp:channel_layouts=stereo,"
        f"loudnorm=I={bed_lufs:.1f}:TP=-2:LRA=7:linear=true[bed];"
        f"[bed][nar]sidechaincompress=threshold={duck_threshold}:"
        f"ratio={duck_ratio}:attack={duck_attack_ms}:release={duck_release_ms}[ducked];"
        "[nar][ducked]amix=inputs=2:duration=first:normalize=0[mix];"
        "[mix]aformat=sample_fmts=fltp:channel_layouts=stereo,"
        f"loudnorm=I={mix_lufs:.1f}:TP={true_peak}:LRA={lra:.1f}:linear=true,"
        f"highpass=f={high_pass_freq}[sweet]"
    )
    return graph, "[sweet]"


def sweeten_audio(
    ffmpeg: str,
    narration_path: Path,
    music_path: Path,
    output_path: Path,
    *,
    duration: float,
) -> None:
    """Render the sweetened mix (PCM 16-bit WAV) from narration + a music bed."""
    graph_str, map_label = build_sweeten_graph(duration=duration)
    command = [
        ffmpeg,
        "-y",
        "-i",
        str(narration_path),
        "-stream_loop",
        "-1",
        "-i",
        str(music_path),
        "-filter_complex",
        graph_str,
        "-map",
        map_label,
        "-ar",
        "48000",
        "-c:a",
        "pcm_s16le",
        str(output_path),
    ]
    run_command(command, "Failed to sweeten audio.")
