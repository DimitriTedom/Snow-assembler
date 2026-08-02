import { describe, expect, it } from "vitest";

import {
  formatCutAheadLabel,
  formatCutLabel,
  formatDuration,
  formatGradeLabel,
  formatMoveLabel,
  formatPhase,
} from "./labels";

describe("formatDuration", () => {
  it("formats seconds as m + s", () => {
    expect(formatDuration(0)).toBe("0m 0.0s");
    expect(formatDuration(65.4)).toBe("1m 5.4s");
    expect(formatDuration(3600)).toBe("60m 0.0s");
  });
});

describe("formatMoveLabel", () => {
  it("maps known kinds", () => {
    expect(formatMoveLabel("zoom_in")).toBe("zoom in");
    expect(formatMoveLabel("zoom_out")).toBe("zoom out");
    expect(formatMoveLabel("pan_left")).toBe("pan left");
    expect(formatMoveLabel("pan_right")).toBe("pan right");
    expect(formatMoveLabel("pan_up")).toBe("pan up");
    expect(formatMoveLabel("pan_down")).toBe("pan down");
    expect(formatMoveLabel("drift")).toBe("drift");
    expect(formatMoveLabel("rotate")).toBe("rotate");
  });

  it("falls back to humanized snake_case", () => {
    expect(formatMoveLabel("tilt_up")).toBe("tilt up");
  });
});

describe("formatCutLabel", () => {
  it("labels hard cuts without a duration", () => {
    expect(formatCutLabel("none", 0)).toBe("hard cut");
  });

  it("appends the duration for fades and wipes", () => {
    expect(formatCutLabel("crossfade", 0.4)).toBe("crossfade 0.40s");
    expect(formatCutLabel("fade_black", 1.234)).toBe("fade to black 1.23s");
    expect(formatCutLabel("wipe_left", 0.5)).toBe("wipe 0.50s");
    expect(formatCutLabel("slide_left", 0.75)).toBe("slide 0.75s");
  });

  it("falls back to humanized mode names", () => {
    expect(formatCutLabel("fade_white", 0.5)).toBe("fade white 0.50s");
  });
});

describe("formatCutAheadLabel", () => {
  it("formats a lead in seconds", () => {
    expect(formatCutAheadLabel(0)).toBe("lead 0.00s");
    expect(formatCutAheadLabel(0.2)).toBe("lead 0.20s");
    expect(formatCutAheadLabel(0.346)).toBe("lead 0.35s");
  });
});

describe("formatGradeLabel", () => {
  it("labels grade strength buckets", () => {
    expect(formatGradeLabel(0)).toBe("Off");
    expect(formatGradeLabel(0.2)).toBe("Subtle");
    expect(formatGradeLabel(0.55)).toBe("Moderate");
    expect(formatGradeLabel(0.8)).toBe("Cinematic");
  });
});

describe("formatPhase", () => {
  it("maps known phases", () => {
    expect(formatPhase("rendering_clips")).toBe("Rendering scenes");
    expect(formatPhase("concatenating")).toBe("Applying transitions");
    expect(formatPhase("muxing_audio")).toBe("Muxing narration");
    expect(formatPhase("starting")).toBe("Starting");
    expect(formatPhase("done")).toBe("Complete");
  });

  it("falls back to humanized phase", () => {
    expect(formatPhase("cleaning_up")).toBe("cleaning up");
  });
});
