# Contributing to Snow Assembler

Thanks for contributing. This guide covers the codebase layout, how the engine works, and how to extend the "editing variety" system that keeps assembled videos from looking automated.

## Repo layout

```
app/                    Next.js UI (assembler page, API routes proxying the engine)
components/assembler/   Assembler UI components (workspace, presets, progress)
lib/assembler/          Frontend types + engine API payload mapping
engine/                 Python FFmpeg engine (FastAPI service, Dockerized)
  assemble.py           Orchestrates per-scene render → concat → mux
  audio.py              Narration loudness probe (emphasis + boundary tones)
  motion.py             Per-scene camera-move profiles (variety system)
  transitions.py        Per-segment transition profiles (variety system)
  presets.py            Preset definitions (motion/transition/quality combos)
  images.py / videos.py Asset matching against scenes.json
  scenes.py             Scenes JSON parsing (timeline / Snow-transcriber formats)
  main.py               FastAPI endpoints (validate, assemble, jobs)
mcp-server/             MCP tools that call the engine
```

## Dev environment

The engine is Python and runs in Docker; the UI is Next.js.

```bash
npm install --ignore-scripts    # ignore-scripts avoids the & in this repo path breaking node_modules/.bin
npm run db:generate
cp .env.example .env
npm run engine:up               # FFmpeg engine on :8001
npm run dev                     # UI on :3000 (or :3001)
```

To iterate on the engine without Docker, run the Python modules directly from `engine/`:

```bash
cd engine
python -c "import sys; sys.path.insert(0, '.'); ..."   # engine modules import each other from cwd
```

### Checks

- Engine: `python -m py_compile engine/*.py`
- Frontend typecheck: `node node_modules/typescript/bin/tsc --noEmit -p tsconfig.json`
- Tests: `cd engine && python -m pytest` (engine), `npm test` (frontend helpers)
- Formatting: `node node_modules/prettier/bin/prettier.cjs --write <files>`
  (the `&` in `D:\SnowDev\Videos\Youtube\CRAVE & CONQUER\...` breaks `.bin` shims, so invoke binaries through `node` directly)

## How the engine renders an episode

1. `main.py` receives a request (project dir or upload) and applies the preset.
2. `scenes.py` parses the timeline/scenes JSON into `AssemblerScene` objects.
3. `images.py` / `videos.py` match assets to scenes.
4. `assemble.py` renders one clip per scene (`image_to_clip` / `video_to_clip`), concatenates with transitions (`transitions.py`), then muxes narration audio.
5. Progress is reported per scene through the jobs API.

## The editing variety system

Smooth-but-uniform output is what makes generated videos read as automated. Every shot gets the same zoom, every cut the same crossfade. To avoid that, the engine can generate **per-scene** and **per-segment** profiles from a deterministic seed.

### Motion modes (`motion` field)

| Mode | Behavior |
|------|----------|
| `none` | Static, fitted shots (legacy) |
| `ken_burns` | Uniform center zoom-in (legacy, backward compatible) |
| `auto` | Seeded per-scene camera moves: zoom in/out, pan L/R/U/D, drift, subtle rotate |

`auto` is implemented in `engine/motion.py`:

- `MotionProfile` = one scene's move (`kind` + `amount`).
- `generate_motion_profiles(count, mode, seed, intensity)` returns one profile per scene. Same `seed` → same sequence (reproducible renders).
- `build_motion_filter(width, height, profile, duration, fps)` builds the FFmpeg `-vf` chain.
  - Zoom-ins use the fitted/padded base (no content loss).
  - Pans, zoom-outs, drift and rotate use a full-bleed cover crop so movement never reveals black bars.
  - `intensity` scales the zoom targets / pan zooms / rotation angles.
- Kinds are weighted and never repeat back-to-back, so the pacing feels curated rather than random.

### Transition modes (`transition` field)

| Mode | Behavior |
|------|----------|
| `none` | Hard cuts everywhere |
| `crossfade` / `fade_black` / `wipe_left` / `slide_left` | That one transition everywhere (legacy) |
| `auto` | Seeded mix of hard cuts + fades + wipes, each duration jittered around `transitionDuration` |

`auto` is implemented in `engine/transitions.py`:

- `TransitionProfile` = one cut's `mode` + `duration`.
- `build_transition_profiles(segment_count, transition, transition_duration, seed)` builds one profile per segment.
- `concat_clips` splits the sequence into "runs" at hard cuts, renders each run with its own `xfade` chain, then joins runs with the `concat` filter (a true cut). Segments that are hard cuts never render through `xfade`.

### Reproducibility

- `seed` (int, optional) drives both motion and transition profiles. Same seed + same inputs → byte-identical output.
- No seed → a random seed is used each run, so consecutive renders differ.

### Narration-aware editing

When `motion="auto"` or `transition="auto"` and an audio track is supplied, the engine first probes the narration with `engine/audio.py`:

- `probe_narration(audio_path)` decodes the track to mono s16le (via `ffmpeg`), computes windowed RMS loudness at 16 kHz in 50 ms windows, and smooths it.
- `emphasis_in(scene_start, scene_end)` returns the normalized position (0..1) of the scene's loudest moment. Constant/flat scenes fall back to the scene midpoint so the camera still moves.
- `boundary_tone(prev_end, next_start)` compares the loudness just before a cut with just after it. A large onset → hard cut (or a faster wipe on a beat); a small onset → dissolve on a breath.
- `retimed_boundaries(boundaries)` finds the longest quiet run near each scene boundary and snaps the cut to its center — cutting on the breath, not mid-word. The snapped gaps still sum to the same total, so the video length never changes.
- **Cut-ahead pacing** (`cut_ahead`, default `True`; `cut_ahead_max`, default `0.35`): beat cuts (hard `boundary_tones` that were *not* snapped onto a pause) lead the narration by a seeded `0.1–cut_ahead_max` seconds — an L-cut push where the next image appears just before its line lands. Breath cuts and un-probed edits stay put, and every scene keeps ≥ `0.5s`. Like retiming, the leads sum to zero overall, so length is unchanged.

`assemble.py` feeds the probe into the variety system:

- **Motion timing**: `MotionProfile.start_fraction` / `peak_fraction` describe a hold → move → hold. The move lands on the emphasized word (`_LEAD_SECONDS = 0.25` before the peak), so the camera settles exactly when the narration hits.
- **Transition choice**: `_pick_transition` biases the seeded mix with `_HARD_BIAS` / `_SOFT_BIAS` weights toward hard cuts/wipes on beats and dissolves on breaths. Transition durations are jittered faster on hard boundaries, slower on soft ones.
- **Pause retiming** (`retime`, default `True`): the probe's snapped boundaries become effective per-scene durations, so each clip is rendered shorter/longer to end exactly on the breath. A boundary that snapped onto a pause is forced to a **hard cut** (`_boundary_tones` returns `True`), which is why cut-on-breath segments come out as true cuts.
- The probe is **non-fatal**: if the track can't be decoded, the engine degrades to un-biased random variety. Same seed still reproduces once inputs (audio included) match.
- `narration_probe` (bool, default `True`) disables the probe entirely when `False`: no emphasis timing, no beat bias, and no pause retiming. `retime` requires `narration_probe`.

### Post grade

A final per-scene grade makes the render read as filmed rather than synthetic:

- `grade` (float, default `0.0`, clamped `0..1`) scales a subtle post look: `eq` contrast/saturation lift, a `vignette`, and `noise` film grain. Grain is seeded from the run seed (`all_seed`, per scene), so same seed + inputs → byte-identical frames. `0.0` appends no filters at all, so existing renders are untouched.
- `letterbox` (bool, default `False`) adds cinema bars on top and bottom via `pad`, growing the frame height by 25% (bar height is `round(height * 0.125)` per side; even input heights stay even for `yuv420p`).

The grade chain is built by `build_grade_filter(width, height, *, grade, letterbox, seed)` in `engine/assemble.py` and appended to each scene's motion filter graph in `image_to_clip` / `video_to_clip` (order: `eq` → `vignette` → `noise` → `pad`). Because every clip gets the same grade, transitions remain consistent and the concat/xfade paths never see resolution mismatches.

### B-roll & lower-thirds

Per-scene overlays make flat slideshows read as hand-built:

- **B-roll picture-in-picture** (`b_roll`, default `False`; image episodes): a seeded ~25%-width frame of a leftover image overlays the bottom-right of roughly a third of interior scenes (never the first or last). Sources resolve in `resolve_b_roll_images` (main.py) as: explicit `b_roll_images_dir` → a `b_roll/` subfolder → images that did not match any scene. No source → the feature is silently skipped, never a failure.
- **Lower-third titles** (`overlay_text`, default `False`): each scene's non-empty label is drawn as a bottom-center caption that fades in at `t=0.6s`. Text is escaped (`%` → `%%`, apostrophes round-trip through filtergraph quoting); the font is resolved from `_FONT_CANDIDATES` (DejaVu Sans in the container — installed in the Dockerfile via `fontconfig` + `fonts-dejavu-core`).
- PiP uses a second looping input and `shortest=1`; the overlay graph (`build_overlay_graph` in `engine/assemble.py`) returns a `filter_complex` + map label, and falls back to the plain `-vf` path when a scene has nothing to overlay — so renders stay byte-identical whenever overlays are off.

### Audio sweetening

A final mixing pass makes the narration read as a produced track (`sweeten_audio`, default `False`):

- **Music bed** (`music_path`, optional; project-relative or absolute): when supplied, it is looped with `-stream_loop -1` and trimmed to the episode length. Without one, `engine/audio_mix.py` synthesizes a **seeded ambient pad** — a 4-chord Am–F–C–G progression rendered to a stereo 16-bit 44.1 kHz WAV with the standard library only (`array`/`math`/`wave`), fully deterministic from the run seed. Same seed → same bed, so byte-determinism holds.
- **Filter graph** (`build_sweeten_graph` in `engine/audio_mix.py`): normalize narration and bed separately (loudnorm, `linear=true`), duck the bed under the narration with `sidechaincompress` (threshold `0.05`, ratio `8`, 40 ms attack / 400 ms release), `amix` both (stereo forced before/after so the mix never collapses to mono), then master the mix with `loudnorm I=-14:TP=-1.5:LRA=11` and a `highpass f=80` on the voice chain. Output is PCM 48 kHz stereo.
- The sweetened track replaces the raw narration at the mux step (`_prepare_sweetened_audio` in `engine/assemble.py`, before `mux_audio`), so the final container keeps its usual H.264 + AAC 192 kbit/s.

### Introspection

`AssemblyResult` now carries what was actually chosen, so renders are explainable:

- `motion_profiles` — one entry per scene (`kind`, `amount`, `startFraction`, `peakFraction`) or `None` for static.
- `boundary_tones` — per-cut `True` (beat or snapped pause) / `False` (breath), or `None` when probing was off.
- `transition_profiles` — per-cut `mode` + applied `duration`.
- `scene_durations` — effective per-scene durations when pause retiming and/or cut-ahead moved cuts (else `None`).
- `cut_ahead_offsets` — per-cut seconds the visual leads the narration (`0.0` = on the line), `None` when no L-cuts applied.
- `b_roll_profiles` — per-scene `{scene, image}` for every PiP insert, `None` when B-roll is off or had no sources.
- `text_overlays` — per-scene `{scene, text}` for every lower-third, `None` when titles are off.

`concat_clips` returns the transition profiles it applied; `MotionProfile` / `TransitionProfile` both expose `to_dict()` for serialization. The UI shows a compact "Moves: … · Cuts: … · Retimed: …" summary after each render.

### Presets

`engine/presets.py` (and its mirror `lib/assembler/presets.ts`) map preset ids to defaults. The two variety presets:

- `slideshow-natural` — `motion=auto`, `transition=auto`, `motionIntensity=1.0`, `grade=0.3`, standard quality. Default for the image slideshow workflow.
- `slideshow-aggressive` — `motion=auto`, `transition=auto`, `motionIntensity=1.35`, `grade=0.4`, high quality.
- `slideshow-cinematic` — `motion=ken_burns`, `transition=fade_black`, `grade=0.6`, high quality.

Presets can carry optional `motionIntensity`, `grade`, and `letterbox`; `apply_preset` in `main.py` applies them to the request.

## Adding a new camera move

1. Add the kind to `MotionKind` in `engine/motion.py`.
2. Set its weight in `_KIND_WEIGHTS`.
3. Handle its `amount` range in `_amount_for`.
4. Emit its zoompan/rotate expression in `build_motion_filter` / `_zoompan_expression` / `_rotate_filter`.
5. If it reveals black bars (zoom-out, pan), make sure it uses the full-bleed `_cover_base` rather than the fitted `_fit_base`.

## Adding a new transition

1. Add the mode to `TransitionMode` in `engine/transitions.py`.
2. Add its `xfade` name to `_XFADE_MAP`.
3. If it should appear in `auto` mixes, add it to `_AUTO_TYPES` / `_AUTO_WEIGHTS`.

## Testing

The engine has a pytest suite in `engine/tests/` covering the pure logic (scenes parsing, motion/transition profiles, audio probe + pause retiming + cut-ahead pacing, the post-grade filter chain, asset matching, the sweetening bed + filter graph) plus FFmpeg integration renders (episode assembly, determinism, codec output, grade/letterbox, b-roll/lower-thirds, sweetened audio).

```bash
cd engine
python -m pip install -r requirements-dev.txt
python -m pytest
```

Notes:

- Integration tests in `tests/test_assemble.py` skip automatically when `ffmpeg` is not on `PATH`.
- The suite renders small drafts (320×180, `quality="draft"`), so it runs in ~15 s.
- `tests/helpers.py` builds tiny PNGs and WAVs with the standard library only (no PIL/numpy dependency).

The frontend has a vitest suite for the pure display helpers (`npm test`, run via `node node_modules/vitest/vitest.mjs run` because of the `&` in the repo path). The helpers live in `lib/assembler/labels.ts` (`formatDuration`, `formatMoveLabel`, `formatCutLabel`, `formatPhase`) and are imported by the assembler workspace. Add tests under `lib/**/*.test.ts`.

### Docker engine e2e

`engine/e2e_api.py` is a full end-to-end check against a **running** engine over the real HTTP API: preset variety, project validation, the jobs endpoint (two same-seed renders asserted byte-identical), introspection fields, pause retiming, output codecs, and the multipart `/assemble/images/upload` path.

```bash
npm run engine:up          # docker compose up engine --build -d
python engine/e2e_api.py   # engine must be reachable on :8001
```

It uses the `engine/test_episode/` fixture (2 images + `scenes.json` + `narration.wav`) by default. Config is via env vars (`ENGINE_E2E_URL`, `ENGINE_E2E_HOST_ROOT`, `ENGINE_E2E_PROJECT`) when your paths differ from the default docker-compose layout. Rendered outputs go to `engine/e2e_tmp/` (gitignored).

Manual smoke path (useful when iterating on FFmpeg filters):

1. Use `engine/test_episode/` (2 images + `scenes.json`). Add a `narration.m4a` for render tests (e.g. `ffmpeg -f lavfi -i "sine=frequency=220:duration=7" -ac 1 -ar 44100 narration.m4a`).
2. Render through `assemble_image_episode` with `motion="auto"` and `transition="auto"` and confirm the MP4 has video + audio (`ffmpeg -i out.mp4`).
3. To exercise the mixed-cut concat path (hard cut + wipe in one timeline), use a 3+ scene timeline and a seed whose `build_transition_profiles` output includes a `"none"` segment.
4. Verify determinism by rendering the same seed twice and comparing file hashes (keep the narration file stable — it feeds the probe).
5. To sanity-check the narration probe itself, generate a burst-y track (`sine` + `volume` enable windows), then assert `emphasis_in` lands inside the loud window and `boundary_tone` is `True` at a quiet→loud boundary.
6. To sanity-check pause retiming, add quiet windows straddling a scene boundary, then assert `retimed_boundaries` snapped that boundary to the pause center and `AssemblyResult.scene_durations` reflects it (while the total still sums to the timeline length).
7. To sanity-check cut-ahead pacing, render with `retime=False` and a narration whose quiet window ends exactly on a scene boundary (a hard onset there). The beat boundary should come back with a positive `AssemblyResult.cut_ahead_offsets` entry, and `scene_durations` should still sum to the timeline.
8. To sanity-check the post grade, render once with `grade=0.6` and once with `grade=0` (same seed): outputs must differ, the graded render must still be H.264/AAC, and two `grade=0.8` renders with the same seed must match byte-for-byte (seeded grain). With `letterbox=True`, `ffprobe` should report the frame 25% taller.
9. To sanity-check overlays, render with `b_roll=True` (drop a couple of extra images into `b_roll/`), `overlay_text=True`, and a timeline whose scenes have labels: `AssemblyResult.b_roll_profiles` and `text_overlays` must list the picks, the first/last scenes must have no PiP, and the MP4 must still be H.264/AAC at the requested resolution. Two same-seed runs must match byte-for-byte.
10. To sanity-check audio sweetening, render the same episode once with `sweeten_audio=True` and once without (same seed): outputs must differ, the sweetened MP4 must still be H.264/AAC 48 kHz stereo, two same-seed sweetened runs must match byte-for-byte, and passing a `music_path` must produce a different (but still reproducible) result than the procedural bed. A missing `music_path` file must raise `FileNotFoundError`.
