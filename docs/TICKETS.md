# Cliper Engine — Ticket Tracking Board

> **Architecture & Spec**: [`docs/SPEC.md`](./SPEC.md)  
> **Architecture Decisions**: [`docs/adr/0001-lightweight-pro-architecture.md`](./adr/0001-lightweight-pro-architecture.md)  
> **Tracker Config**: [`docs/agents/issue-tracker.md`](./agents/issue-tracker.md)

---

## Progress Summary

| Milestone | Total | Done | In Progress / Review | Todo / Backlog |
|---|---:|---:|---:|---:|
| **V1 — MVP Core Engine & Web Studio** | 10 | 10 | 0 | 0 |
| **V2 — Pro Polish & Automation Backlog** | 6 | 3 | 0 | 3 |

---

## Milestone V1 — MVP (End-to-End Pro Clipper)

Urutan eksekusi yang disepakati mengikuti 3 fase berdampak tinggi:
1. **Fase 1 (Foundation & Demo)**: `V1-01` → `V1-09` (verifikasi live end-to-end).
2. **Fase 2 (Pro Editing Quality)**: `V1-04` → `V1-05` → `V1-06` (Hook/Emphasis Gemini, Smart Reframing CV, Kinetic Subtitles + Jump-Cut + Zoom + `-14 LUFS`).
3. **Fase 3 (Full Web Studio & Input Flexibility)**: `V1-07` → `V1-08` → `V1-02` → `V1-03`.

| ID | Ticket | Fase | Status | Label | Depends On |
|---|---|---|---|---|---|
| **V1-01** | [Project Bootstrap, Environment & Settings Foundation](./tickets/V1-01-project-bootstrap.md) | Fase 1 | `done` | `ready-for-agent` | — |
| **V1-09** | [Buat Klip — URL Video hingga MP4 Otomatis](./tickets/V1-09-buat-klip-end-to-end.md) | Fase 1 | `done` | `ready-for-agent` | `V1-01` |
| **V1-04** | [Gemini Moment Detector, Viral Scoring & Edit Intelligence](./tickets/V1-04-gemini-moment-detector.md) | Fase 2 | `done` | `ready-for-agent` | `V1-09` |
| **V1-05** | [Smart Reframing & Clip-Only Computer Vision](./tickets/V1-05-smart-reframing-vision.md) | Fase 2 | `done` | `ready-for-agent` | `V1-04` |
| **V1-06** | [FFmpeg Pro Render Engine (Subtitles, Jump-Cut, Zoom & Audio)](./tickets/V1-06-pro-render-engine.md) | Fase 2 | `done` | `ready-for-agent` | `V1-05` |
| **V1-10** | [Fase 2 Quality Fixes (Split-Screen, Groq, Durasi, Max Klip, FFmpeg)](./tickets/V1-10-fase2-quality-fixes.md) | Fase 2 | `done` | `ready-for-agent` | `V1-06` |
| **V1-07** | [Web Studio — Project Input, Live Progress & AI Moment Dashboard](./tickets/V1-07-web-studio-dashboard.md) | Fase 3 | `done` | `ready-for-agent` | `V1-04` |
| **V1-08** | [Web Studio — Interactive 9:16 Clip Editor & MP4 Export](./tickets/V1-08-web-clip-editor-export.md) | Fase 3 | `done` | `ready-for-agent` | `V1-06`, `V1-07` |
| **V1-02** | [Video Ingestion Engine (Dukungan URL & Metadata)](./tickets/V1-02-video-ingestion.md) | Fase 3 | `done` | `ready-for-agent` | `V1-09` |
| **V1-03** | [Pluggable Word-Level Transcription & Silence Detection](./tickets/V1-03-transcription-engine.md) | Fase 3 | `done` | `ready-for-agent` | `V1-02` |

---

## Milestone V2 — Backlog (Future Updates)

| ID | Ticket | Status | Label | Depends On |
|---|---|---|---|---|
| **V2-01** | [Auto B-Roll & Stock Footage Insertion](./tickets/V2-01-auto-broll-stock.md) | `backlog` | `needs-triage` | `V1-06`, `V1-08` |
| **V2-02** | [Auto SFX Library & BGM with Audio Auto-Ducking](./tickets/V2-02-sfx-and-bgm-ducking.md) | `done` | `ready-for-agent` | `V1-06`, `V1-08` |
| **V2-03** | [Multi-Speaker Active Speaker Detection & Lip Tracking](./tickets/V2-03-active-speaker-diarization.md) | `done` | `ready-for-agent` | `V1-05` |
| **V2-04** | [Optional Remotion Motion Graphics Renderer](./tickets/V2-04-remotion-studio-renderer.md) | `done` | `ready-for-agent` | `V1-06`, `V1-08` |
| **V2-05** | [Custom Brand Kit & Reusable Templates](./tickets/V2-05-brand-kit-presets.md) | `backlog` | `needs-triage` | `V1-06`, `V1-08` |
| **V2-06** | [Batch Export, Social Copy Pack & Direct Publish](./tickets/V2-06-batch-export-social-publish.md) | `backlog` | `needs-triage` | `V1-08` |

---

## Legend

- **Status**: `backlog` · `todo` · `in_progress` · `review` · `done`
- **Labels**: `ready-for-agent` · `ready-for-human` · `needs-triage` · `needs-info` · `wontfix`
