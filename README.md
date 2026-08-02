# Snow Assembler

Open-source FFmpeg assembler for **timestamp-synced video episodes** — batch stills or per-scene video clips, matched to any timeline JSON.

**Workflows:** image slideshow (still images + narration) and video clips (trim + concat + mux). Supports crossfades, Ken Burns, quality presets, async jobs with progress, and optional SRT captions.

## Quick start

```bash
npm install --ignore-scripts   # use if your path contains special chars like &
npm run db:generate            # only if you skipped postinstall
cp .env.example .env
npm run engine:up              # FFmpeg engine on :8001
npm run dev                    # UI on :3000 (or :3001 if transcriber uses :3000)
```

Open [http://localhost:3000/assembler](http://localhost:3000/assembler) (or `:3001`).

## Environment

```env
ASSEMBLER_ENGINE_URL=http://localhost:8001
PROJECT_DATA_DIR=D:/Videos                    # mounted as /data/projects in Docker
NEXT_PUBLIC_PROJECT_DATA_ROOT=D:/Videos       # UI path mapping hint
ASSEMBLER_OUTPUT_HOST_DIR=./output            # writable fallback when project dir is read-only
```

## Episode folder layout

### Image slideshow

```
my-episode/
├── timeline.json          # timeline[] or scenes[] with start/end per scene
├── images/
│   ├── SCENE_01.png
│   └── ...
└── narration.m4a
```

### Video clips

```
my-episode/
├── scenes.json            # Snow-transcriber export or custom timeline
├── clips/                 # also: videos/, scenes/, episode/
│   ├── SCENE_01.mp4
│   └── ...
└── narration.m4a
```

## What the engine does

1. Parses timeline JSON (`timeline[]` or Snow-transcriber `scenes[]`)
2. Matches assets by sequential (`SCENE_01`) or timestamp prefix (`0000_`)
3. Renders each scene clip (still → video, or trim existing clip)
4. Concatenates with optional transitions (crossfade, fade-to-black, wipe, slide)
5. Muxes narration audio; optionally exports `.srt` captions
6. Optional per-scene overlays: B-roll picture-in-picture inserts and lower-third titles
7. Optional audio sweetening: duck a music bed under narration and master to −14 LUFS

Docker path mapping:

```
D:/Videos/my-channel/episode-01  →  /data/projects/my-channel/episode-01
```

## Transitions & presets

| Preset               | Motion        | Transition    | Quality      |
| -------------------- | ------------- | ------------- | ------------ |
| slideshow-static     | none          | hard cut      | standard     |
| slideshow-ken-burns  | Ken Burns     | crossfade     | standard     |
| slideshow-cinematic  | Ken Burns     | fade to black | high         |
| slideshow-natural    | auto (varied) | auto (mixed)  | standard     |
| slideshow-aggressive | auto (varied) | auto (mixed)  | high         |
| video-clips-standard | —             | hard cut      | standard     |
| video-clips-smooth   | —             | crossfade     | standard     |
| draft-preview        | none          | hard cut      | draft (fast) |

Variety modes (`motion: auto`, `transition: auto`) generate seeded per-scene camera moves and mixed cuts so output reads as hand-edited. When narration is supplied, the engine also probes its loudness: each camera move **holds → moves → settles** onto the scene's emphasized word, cut types are biased toward hard cuts/wipes on beats and dissolves on breaths, and scene cuts are **snapped into narration pauses** (cut on the breath) so edits never land mid-word. **Cut-ahead pacing** pushes beat cuts a beat early (L-cut) so the next image appears just before its line lands. All of it degrades gracefully if the audio can't be decoded, and same seed + same inputs → byte-identical MP4.

On top of the edit, optional finishing makes it read as filmed, not synthetic: a seeded **post grade** (`grade` 0–1: contrast lift, vignette, film grain; `letterbox` cinema bars), **B-roll picture-in-picture** inserts from leftover images, **lower-third titles** from each scene's label, and **audio sweetening** (`sweeten_audio`: a procedural music bed — or your own `music_path` file — ducked under the narration and mastered to −14 LUFS / −1.5 TP). See [CONTRIBUTING.md](CONTRIBUTING.md) for details.

## Scene JSON formats

| Source               | Example file                  | Key fields                          |
| -------------------- | ----------------------------- | ----------------------------------- |
| **Timeline**         | `timeline.json`               | `timeline[].start_time`, `end_time` |
| **Snow-transcriber** | `snow-transcriber-agent.json` | `scenes[].start`, `end`, `id`       |

## MCP (AI agents)

```bash
npm run mcp:install && npm run mcp:build
```

Tools: `snow_assembler_engine_health`, `snow_assembler_validate_project`, `snow_assembler_assemble_images`

See [mcp-server/MCP_SETUP.md](mcp-server/MCP_SETUP.md).

## Roadmap

- [x] Image assembly with transitions
- [x] Video clip trimming with transitions
- [x] Async jobs + progress polling
- [x] Quality presets (draft / standard / high)
- [x] SRT caption export
- [x] Scene range (partial renders)
- [x] Narration-aware edits (motion emphasis, beat cuts, pause retiming, L-cut pacing)
- [x] Post grade + letterbox
- [x] B-roll picture-in-picture + lower-third titles
- [x] Audio sweetening (ducked music bed, loudnorm master)
- [ ] Upload-mode job polling
- [ ] Preset import/export

## License

MIT — clone it, fork it, use it for any channel.
