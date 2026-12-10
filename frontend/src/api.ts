export type Status = 'queued' | 'running' | 'ready' | 'failed'
export type Stage = 'queued' | 'download' | 'transcribe' | 'analyze' | 'render' | 'ready'
export type DurationPreset = 'auto' | 'short' | 'standard' | 'long'
export type ClipLanguage = 'auto' | 'id' | 'en'
export type ProjectMode = 'draft' | 'auto'
export type JobAction = 'full' | 'discover' | 'discover_more' | 'render_drafts'

export interface ViralScoreBreakdown {
  overall: number
  hook?: number | null
  pacing?: number | null
  value_or_emotion?: number | null
  reasoning?: string | null
}

export interface DraftMoment {
  id: string
  title: string
  start_s: number
  end_s: number
  duration_s: number
  score: number
  viral_score?: ViralScoreBreakdown | null
  category?: string | null
  hook_text?: string | null
  summary?: string | null
  snippet?: string | null
  reasoning?: string | null
  recommended_layout?: string | null
  social_caption?: string | null
  watch_url: string
  rendered: boolean
  clip_id?: string | null
}

export interface Clip {
  id: string
  title: string
  filename?: string | null
  start_s: number
  end_s: number
  score: number
  viral_score?: ViralScoreBreakdown | null
  category?: string | null
  hook_text?: string | null
  reasoning?: string | null
  content_type?: string | null
  layout_mode?: string | null
  subtitle_preset?: string | null
  social_caption?: string | null
  play_url: string
  download_url: string
  thumbnail_url?: string | null
  thumbnail_download_url?: string | null
}

export interface Project {
  id: string
  url: string
  source_title?: string | null
  channel_name?: string | null
  channel_handle?: string | null
  thumbnail?: string | null
  duration?: number | null
  status: Status
  mode?: ProjectMode
  max_clips?: number
  duration_preset?: DurationPreset
  language?: ClipLanguage
  created_at?: string
  job_id: string
  job_action?: JobAction
  stage: Stage
  stage_detail?: string | null
  progress: number
  error: string | null
  drafts?: DraftMoment[]
  clips: Clip[]
}

export interface ProjectSummary {
  id: string
  url: string
  source_title?: string | null
  channel_name?: string | null
  channel_handle?: string | null
  thumbnail?: string | null
  status: Status
  mode?: ProjectMode
  stage: Stage
  progress: number
  max_clips: number
  duration_preset: DurationPreset
  language: ClipLanguage
  clip_count: number
  draft_count?: number
  created_at: string
  error: string | null
}

export type LayoutMode = 'solo_face_track' | 'podcast_split' | 'podcast_auto_switch' | 'gaming_webcam' | 'blur_fill'
export type SubtitlePreset = 'bold_viral' | 'clean_editorial' | 'minimal_cinematic'
export type WordEmphasis = 'none' | 'highlight' | 'alert'
export type SfxName = 'whoosh' | 'pop' | 'ding' | 'riser'

export interface SfxCue {
  t: number
  name: SfxName
  volume: number
}

export interface AudioTrack {
  id: string
  label: string
  builtin: boolean
  url: string
}

export interface AudioLibrary {
  sfx: AudioTrack[]
  bgm: AudioTrack[]
}

export interface TimeRange {
  start: number
  end: number
}

export interface CaptionWord extends TimeRange {
  word: string
  emphasis: WordEmphasis | string
}

export interface ClipBranding {
  watermark_text?: string | null
  watermark_position: WatermarkPosition
  source_credit_text?: string | null
}

export interface ClipEditPlan {
  clip_id: string
  project_id: string
  source_start: number
  source_end: number
  title: string
  category?: string | null
  social_caption?: string | null
  hook_overlay: {
    enabled: boolean
    text: string
    duration_sec: number
  }
  viral_score: ViralScoreBreakdown
  content_type: string
  layout: {
    mode: LayoutMode
    crop_keyframes: { t: number; cx: number; cy: number; scale: number }[]
    split_regions?: Record<string, unknown>[] | null
    split_windows?: TimeRange[] | null
  }
  pacing: {
    jump_cut_enabled: boolean
    min_silence_sec: number
    keep_segments: TimeRange[]
    punch_in_moments: number[]
  }
  captions: {
    preset: SubtitlePreset
    safe_zone: string
    color_theme?: string
    words: CaptionWord[]
  }
  audio: {
    normalize_lufs: number | null
    voice_clarity: boolean
    voice_volume: number
    bgm_track: string | null
    bgm_volume: number
    bgm_ducking: boolean
    sfx_enabled: boolean
    sfx_volume: number
    sfx_cues: SfxCue[]
  }
  branding?: ClipBranding | null
}

export interface ClipPlanResponse {
  clip_id: string
  project_id: string
  source_duration: number | null
  clip: Clip | null
  plan: ClipEditPlan
}

export interface SystemHealth {
  ffmpeg: boolean
  ffprobe: boolean
  yt_dlp: boolean
  video_encoder: string | null
}

export type TranscriptionProvider = 'local_whisper' | 'groq'
export type WatermarkPosition = 'top_center' | 'anti_theft'
export type PodcastLayoutPref = 'auto' | 'podcast_auto_switch' | 'podcast_split'
export type RenderEngine = 'ffmpeg' | 'remotion'

export interface RendererStatus {
  active_engine: RenderEngine
  ffmpeg: {
    available: boolean
    video_encoder: string | null
  }
  remotion: {
    node_available: boolean
    package_ready: boolean
    remotion_ready: boolean
    browser_available: boolean
    browser_path: string | null
    resources: {
      platform: string
      cpu_count: number
      total_ram_gb: number
      avail_ram_gb: number
      recommended_concurrency: number
      offthread_cache_mb: number
    }
  }
}

export interface Settings {
  gemini_configured: boolean
  gemini_api_key_masked: string | null
  gemini_model: string
  transcription_provider: TranscriptionProvider
  groq_configured: boolean
  groq_api_key_masked: string | null
  brand_watermark: string | null
  watermark_position: WatermarkPosition
  show_source_credit: boolean
  default_podcast_layout: PodcastLayoutPref
  default_bgm_track: string | null
  default_bgm_volume: number
  default_bgm_ducking: boolean
  default_sfx_enabled: boolean
  default_sfx_volume: number
  render_engine: RenderEngine
}

export interface SettingsUpdate {
  gemini_model: string
  transcription_provider: TranscriptionProvider
  gemini_api_key?: string
  groq_api_key?: string
  brand_watermark?: string | null
  watermark_position?: WatermarkPosition
  show_source_credit?: boolean
  default_podcast_layout?: PodcastLayoutPref
  default_bgm_track?: string | null
  default_bgm_volume?: number
  default_bgm_ducking?: boolean
  default_sfx_enabled?: boolean
  default_sfx_volume?: number
  render_engine?: RenderEngine
}

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message)
  }
}

const connectionError = 'Tidak dapat terhubung ke server Cliper.'

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, options)
  } catch (error) {
    if (options?.signal?.aborted) throw error
    throw new Error(connectionError)
  }

  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail: unknown = body?.detail
    const message = Array.isArray(detail)
      ? detail.flatMap((item) => typeof item?.msg === 'string' ? [item.msg] : []).join(' ')
      : typeof detail === 'string' ? detail : ''
    throw new ApiError(message || `Permintaan gagal (${response.status}).`, response.status)
  }

  if (response.status === 204) {
    return undefined as T
  }

  return response.json().catch(() => { throw new Error('Respons server tidak dapat dibaca.') })
}

function json(method: string, body: unknown): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}

export interface CreateProjectOptions {
  maxClips?: number
  durationPreset?: DurationPreset
  language?: ClipLanguage
  mode?: ProjectMode
}

export const api = {
  getHealth: (signal: AbortSignal) => request<SystemHealth>('/health', { signal }),
  listProjects: (signal: AbortSignal) => request<ProjectSummary[]>('/projects', { signal }),
  createProject: (url: string, options: CreateProjectOptions = {}) =>
    request<Project>('/projects/from-url', json('POST', {
      url,
      max_clips: options.maxClips ?? 5,
      duration_preset: options.durationPreset ?? 'auto',
      language: options.language ?? 'auto',
      mode: options.mode ?? 'draft',
    })),
  getProject: (id: string, signal: AbortSignal) =>
    request<Project>(`/projects/${encodeURIComponent(id)}`, { signal }),
  deleteProject: (id: string) =>
    request<void>(`/projects/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  retryProject: (id: string) =>
    request<Project>(`/projects/${encodeURIComponent(id)}/retry`, { method: 'POST' }),
  renderDrafts: (projectId: string, draftIds: string[], renderEngine?: RenderEngine | null) =>
    request<Project>(`/projects/${encodeURIComponent(projectId)}/drafts/render`, json('POST', {
      draft_ids: draftIds,
      ...(renderEngine ? { render_engine: renderEngine } : {}),
    })),
  discoverMoreDrafts: (projectId: string, count = 8) =>
    request<Project>(`/projects/${encodeURIComponent(projectId)}/drafts/discover-more`, json('POST', {
      count,
    })),
  mergeDrafts: (projectId: string, draftIds: string[], title?: string) =>
    request<Project>(`/projects/${encodeURIComponent(projectId)}/drafts/merge`, json('POST', {
      draft_ids: draftIds,
      ...(title?.trim() ? { title: title.trim() } : {}),
    })),
  updateDraft: (projectId: string, draftId: string, patch: { start_s?: number; end_s?: number; title?: string }) =>
    request<Project>(`/projects/${encodeURIComponent(projectId)}/drafts/${encodeURIComponent(draftId)}`, json('PATCH', patch)),
  getClipPlan: (clipId: string, signal: AbortSignal) =>
    request<ClipPlanResponse>(`/clips/${encodeURIComponent(clipId)}/plan`, { signal }),
  updateClipPlan: (clipId: string, plan: ClipEditPlan) =>
    request<ClipPlanResponse>(`/clips/${encodeURIComponent(clipId)}/plan`, json('PUT', plan)),
  exportClip: (clipId: string) =>
    request<ClipPlanResponse>(`/clips/${encodeURIComponent(clipId)}/export`, { method: 'POST' }),
  uploadClipThumbnail: (clipId: string, blob: Blob) =>
    request<ClipPlanResponse>(`/clips/${encodeURIComponent(clipId)}/thumbnail`, {
      method: 'PUT',
      headers: { 'Content-Type': blob.type || 'image/jpeg' },
      body: blob,
    }),
  regenerateAutoThumbnail: (clipId: string) =>
    request<ClipPlanResponse>(`/clips/${encodeURIComponent(clipId)}/thumbnail/auto`, { method: 'POST' }),
  getSettings: (signal: AbortSignal) => request<Settings>('/settings', { signal }),
  updateSettings: (settings: SettingsUpdate) => request<Settings>('/settings', json('PUT', settings)),
  getRenderers: (signal?: AbortSignal) => request<RendererStatus>('/renderers', signal ? { signal } : undefined),
  getAudioLibrary: (signal?: AbortSignal) => request<AudioLibrary>('/audio/library', signal ? { signal } : undefined),
  uploadBgm: (file: File) =>
    request<AudioTrack>(`/audio/bgm?filename=${encodeURIComponent(file.name)}`, {
      method: 'POST',
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
      body: file,
    }),
  deleteBgm: (trackId: string) =>
    request<void>(`/audio/bgm/${encodeURIComponent(trackId)}`, { method: 'DELETE' }),
}
