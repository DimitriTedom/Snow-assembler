from __future__ import annotations

import array
import math
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

PROBE_SAMPLE_RATE = 16_000
WINDOW_SECONDS = 0.05
_AMP = 32768.0


@dataclass(frozen=True)
class NarrationProbe:
    """Windowed loudness envelope of a narration track.

    ``rms[i]`` is the RMS amplitude (0..1) of the i-th ``window_seconds``
    window. All lookups clamp out-of-range indices, so scenes may safely
    exceed the audio duration.
    """

    sample_rate: int
    window_seconds: float
    rms: tuple[float, ...]
    duration: float

    @property
    def window_count(self) -> int:
        return len(self.rms)

    def energy_at(self, seconds: float) -> float:
        index = self._index(seconds)
        return self.rms[index]

    def emphasis_in(self, start: float, end: float) -> float:
        """Return the normalized position (0..1) inside [start, end] where the
        narration is loudest (smoothed), 0.5 if the scene is effectively silent.
        """
        if end <= start:
            return 0.5
        i0 = self._index(start)
        i1 = min(self.window_count - 1, int(end / self.window_seconds))
        if i1 <= i0:
            return 0.5

        smoothed = self._smooth()
        window = smoothed[i0 : i1 + 1]
        scene_mean = sum(window) / len(window)
        if scene_mean < 1e-4:
            return 0.5

        peak_val = max(window)
        min_val = min(window)
        if peak_val - min_val <= max(0.02, peak_val * 0.25):
            return 0.5

        peak_i = i0 + max(range(len(window)), key=lambda offset: window[offset])
        frac = (peak_i * self.window_seconds - start) / (end - start)
        return max(0.0, min(frac, 1.0))

    def boundary_tone(self, prev_end: float, next_start: float) -> bool:
        """True when a scene boundary falls on a sharp beat (sudden onset or a
        local spike), False for a breath/pause. Used to pick cut types.
        """
        boundary = (prev_end + next_start) / 2.0
        center = self._index(boundary)
        if center >= self.window_count:
            return False

        before = self.rms[max(0, center - 3) : center]
        after = self.rms[center : min(self.window_count, center + 3)]
        local = self.rms[max(0, center - 1) : min(self.window_count, center + 2)]

        before_mean = _mean(before)
        after_mean = _mean(after)
        local_peak = max(local) if local else 0.0

        onset = after_mean - before_mean
        if onset > max(0.008, before_mean * 0.6):
            return True
        if local_peak > max(0.05, after_mean * 1.8):
            return True
        return False

    def retimed_boundaries(
        self,
        boundaries: list[float],
        *,
        end: float | None = None,
        window: float = 0.75,
        min_hold: float = 0.5,
        max_shift: float = 0.6,
    ) -> tuple[list[float], list[bool]]:
        """Snap each scene boundary into the nearest narration pause.

        A hand editor cuts on the breath, not mid-sentence, so each boundary
        is moved to the quietest point inside the surrounding silence (capped
        at ``max_shift``). Returns ``(retimed, snapped)``:

        - ``retimed`` holds the adjusted cut points. Their consecutive gaps
          still sum to ``end`` (default: the track duration), so retiming
          never changes the total video length — it only relocates where each
          new image appears.
        - ``snapped[i]`` is True when boundary i actually moved onto a pause.
        """
        total = self.duration if end is None else min(self.duration, end)
        threshold = max(0.002, 0.2 * max(self.rms, default=0.0))

        retimed: list[float] = []
        snapped_flags: list[bool] = []
        prev = 0.0
        for t in boundaries:
            low = max(0.0, t - window)
            high = min(total, t + window)
            run = self._pause_run(low, high, threshold)
            point = t
            snapped = False
            if run is not None:
                run_start, run_end, center = run
                adjacency = min(0.25, max_shift)
                if run_start - adjacency <= t <= run_end + adjacency:
                    if abs(center - t) <= max_shift:
                        snapped = True
                        point = center

            lower = prev + min_hold
            upper = total - min_hold
            if point < lower or point > upper:
                point = t if lower <= t <= upper else min(max(t, lower), upper)
                snapped = False

            retimed.append(point)
            snapped_flags.append(snapped)
            prev = point
        return retimed, snapped_flags

    def _pause_run(
        self,
        low: float,
        high: float,
        threshold: float,
    ) -> tuple[float, float, float] | None:
        """Longest quiet run inside ``[low, high]``.

        Returns ``(start, end, center)`` in seconds (center is the breath
        point to cut on), or None when the window has no quiet windows.
        """
        if self.window_count == 0:
            return None
        i0 = self._index(low)
        i1 = min(self.window_count - 1, int(high / self.window_seconds))
        if i1 < i0:
            return None

        runs: list[tuple[int, int]] = []
        start: int | None = None
        for index in range(i0, i1 + 1):
            if self.rms[index] < threshold:
                if start is None:
                    start = index
            elif start is not None:
                runs.append((start, index - 1))
                start = None
        if start is not None:
            runs.append((start, i1))
        if not runs:
            return None

        best_start, best_end = max(runs, key=lambda run: run[1] - run[0])
        return (
            best_start * self.window_seconds,
            (best_end + 1) * self.window_seconds,
            ((best_start + best_end) / 2.0) * self.window_seconds,
        )

    def _index(self, seconds: float) -> int:
        if self.window_count == 0:
            return 0
        index = int(seconds / self.window_seconds)
        return max(0, min(index, self.window_count - 1))

    def _smooth(self) -> list[float]:
        rms = list(self.rms)
        if len(rms) < 3:
            return rms
        out = [0.0] * len(rms)
        out[0] = (rms[0] + rms[1]) / 2.0
        out[-1] = (rms[-2] + rms[-1]) / 2.0
        for i in range(1, len(rms) - 1):
            out[i] = (rms[i - 1] + rms[i] + rms[i + 1]) / 3.0
        return out


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def probe_narration(
    audio_path: Path,
    sample_rate: int = PROBE_SAMPLE_RATE,
    window_seconds: float = WINDOW_SECONDS,
) -> NarrationProbe:
    """Decode the narration to mono PCM and build a windowed RMS envelope.

    Raises RuntimeError if FFmpeg is missing or the file cannot be decoded.
    """
    samples = _decode_pcm(audio_path, sample_rate)
    window = max(1, int(sample_rate * window_seconds))

    rms: list[float] = []
    count = len(samples)
    for offset in range(0, count, window):
        chunk = samples[offset : offset + window]
        energy = sum(sample * sample for sample in chunk)
        rms.append(math.sqrt(energy / len(chunk)) / _AMP)

    duration = count / sample_rate
    return NarrationProbe(
        sample_rate=sample_rate,
        window_seconds=window_seconds,
        rms=tuple(rms),
        duration=duration,
    )


def _decode_pcm(audio_path: Path, sample_rate: int) -> array.array:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not installed or not available on PATH.")

    fd, tmp = tempfile.mkstemp(suffix=".pcm")
    try:
        os.close(fd)
        command = [
            ffmpeg,
            "-v",
            "error",
            "-i",
            str(audio_path),
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-f",
            "s16le",
            "-y",
            tmp,
        ]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0:
            detail = (result.stderr or "Unknown FFmpeg decode error.").strip()
            raise RuntimeError(detail)

        samples = array.array("h")
        with open(tmp, "rb") as handle:
            samples.frombytes(handle.read())
        return samples
    finally:
        os.unlink(tmp)
