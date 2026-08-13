# Snow Assembler

Open-source FFmpeg engine & UI for **timestamp-synced video episodes** — turning batch 2D stills or video clips into high-retention, YouTube-ready video episodes synced to voiceover narration timelines.

---

## ⚡ Quick Selection Guide (Human & AI Agent Cheat Sheet)

To prevent videos from looking like flat synthetic AI slideshows ("AI Flop"), **Snow Assembler** uses procedural camera moves, beat-aware L-cut timing, post-color grading, film grain, and broadcast audio sweetening.

### Which Preset to Choose for Which Result?

| Desired Style / Goal | Recommended Preset | Key Settings | What it Does (Anti-AI Flop Magic) |
|:---|:---|:---|:---|
| 🚀 **High-Retention Mastermind / POV** *(Recommended)* | `slideshow-aggressive` | `motion: auto`, `transition: auto`, `grade: 0.4`, `sweeten_audio: true`, `cut_ahead: true`, `fps: 60` | **Fast, punchy & human-edited.** Snappy L-cuts 0.2s before narration lands, camera holds → moves → settles on emphasized words, seeded film grain + contrast lift, 60 FPS ultra-smooth playback. |
| 🎬 **Cinematic Suspense / Dark Film Trailer** | `slideshow-cinematic` | `motion: ken_burns`, `transition: fade_black`, `grade: 0.6`, `letterbox: true`, `quality: high` | **Film-trailer aesthetic.** 2.39:1 cinema black bars, dark vignette, heavy film grain, dramatic fade-to-black scene cuts. |
| 🎙️ **Documentary & Historical Explainer** | `slideshow-natural` | `motion: auto`, `transition: crossfade`, `grade: 0.3`, `sweeten_audio: true` | **Smooth & organic.** Natural camera panning, subtle crossfades, gentle color warm-up, broadcast audio mastering. |
| ⚡ **Fast Draft Preview (5-Second Check)** | `draft-preview` | `motion: none`, `transition: none`, `quality: draft`, `fps: 24` | **Ultra-fast encode.** Hard cuts without filters to quickly verify narration sync before final 60 FPS render. |

---

## 🚀 Engine Setup & Launch

```bash
cd "D:/SnowDev/Videos/Youtube/CRAVE & CONQUER/Snow-assembler"
npm run engine:up              # Start FFmpeg Python Engine container on :8001
npm run dev                    # Start Next.js Web UI on :3000 (or :3001)
```

- **Engine Health Endpoint**: `http://localhost:8001/health`
- **Web UI URL**: `http://localhost:3000/assembler`
- **Async Job Launch Endpoint**: `POST http://localhost:8001/assemble/jobs`
- **Job Status Polling Endpoint**: `GET http://localhost:8001/assemble/jobs/{job_id}`

---

## 📁 Episode Workspace Layout

```
episodes/ep01-framed-mastermind/
├── snow-transcriber-agent.json  # Timeline file (contains scene array with start/end timestamps)
├── narration.m4a                # Narration audio file
└── images/                      # Scene image assets
    ├── 001_...jpg
    ├── 002_...jpg
    └── ... (1:1 matching against snow-transcriber-agent.json)
```

---

## ⚙️ Engine Rendering Parameters (API & MCP)

| Parameter | Type | Default | Description |
|:---|:---|:---|:---|
| `project_dir` | string | *required* | Path to episode workspace (e.g. `/data/projects/In your Shoes/episodes/ep01-framed-mastermind`) |
| `preset_id` | string | `"slideshow-aggressive"` | Preset selector (`slideshow-aggressive`, `slideshow-cinematic`, `slideshow-natural`) |
| `fps` | int | `60` | Frame rate (24, 30, or 60 FPS) |
| `grade` | float | `0.4` | Color grading strength (0.0 to 1.0) — adds contrast lift, vignette, and seeded film grain |
| `letterbox` | bool | `false` | Adds 2.39:1 cinematic top/bottom black bars |
| `cut_ahead` | bool | `true` | Snaps image cuts 0.15s ahead of narration lines (human L-cut editing effect) |
| `sweeten_audio` | bool | `true` | Masters narration audio with EQ, compression, and −14 LUFS loudness normalization |
| `export_captions` | bool | `true` | Exports matching synced `.srt` subtitle file automatically |

---

## 🤖 MCP Tool Interface (For AI Agents)

Build MCP server once:
```bash
npm run mcp:build
```

**MCP Tools Available**:
- `snow_assembler_engine_health`: Verify engine container status on `:8001`.
- `snow_assembler_validate_project`: Perform pre-flight asset matching (0 missing scenes required).
- `snow_assembler_assemble_images`: Trigger image slideshow assembly.

---

## 🧹 Clip Caching & Cache Purging (`.cache-clips`)

Snow Assembler automatically caches rendered clip fragments inside the episode directory at `./episodes/<slug>/.cache-clips/` to speed up re-renders.

> [!WARNING]
> **Important Cache Invalidation Rule for AI Agents & Developers:**
> If you modify image files in `images/` or change scene mapping keys (`match_key`) in `snow-transcriber-agent.json` after an initial render, **Snow Assembler will silently re-use old cached clip fragments** from `.cache-clips`, causing re-rendered MP4s to display old imagery.
> 
> **To force a 100% fresh uncached render:**
> Always delete the `.cache-clips` folder before re-assembling:
> ```bash
> rm -rf "./episodes/<slug>/.cache-clips"
> ```

---

## 📄 License

MIT — Clone, customize, and build high-quality YouTube episodes.

