import '@fontsource-variable/inter'
import '@fontsource/jetbrains-mono/latin-400.css'
import './styles.css'
import { CircleAlert, Clapperboard, Cpu, Film, Link2, LoaderCircle, Plus, Settings2, Sparkles } from 'lucide-react'
import { type FormEvent, StrictMode, useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  api,
  ApiError,
  type Clip,
  type ClipLanguage,
  type Project,
  type ProjectMode,
  type ProjectSummary,
  type RenderEngine,
  type Settings,
  type SystemHealth,
} from './api'
import { ClipEditorModal } from './ClipEditorModal'
import { ProjectHistory } from './ProjectHistory'
import { SettingsDialog } from './SettingsDialog'
import { Progress, Results } from './Workflow'

const waves = [8, 14, 20, 13, 23, 29, 17, 11, 25, 38, 29, 18, 33, 42, 21, 16, 35, 28, 16, 9, 23, 19, 13, 8]
const CLIP_COUNTS = [3, 5, 8] as const
type ClipCount = (typeof CLIP_COUNTS)[number]

const MODE_OPTIONS: { id: ProjectMode; label: string }[] = [
  { id: 'draft', label: 'Kurasi Draft' },
  { id: 'auto', label: 'Langsung Render' },
]

const LANGUAGE_OPTIONS: { id: ClipLanguage; label: string }[] = [
  { id: 'auto', label: 'Auto' },
  { id: 'id', label: 'ID' },
  { id: 'en', label: 'EN' },
]

function StudioArtwork() {
  return (
    <div className="studio-art" aria-hidden="true">
      <div className="art-grid" />
      <div className="art-frames">
        <div className="art-wide-frame" />
        <div className="art-portrait">
          <div className="art-corners" />
          <Film size={27} />
        </div>
        <div className="art-waveform">
          {waves.map((height, index) => <i key={index} style={{ height }} />)}
        </div>
        <div className="art-playhead" />
      </div>
    </div>
  )
}

function activeProjectId() {
  return new URLSearchParams(window.location.search).get('project')
}

function setProjectQuery(id: string | null) {
  const location = new URL(window.location.href)
  if (id) location.searchParams.set('project', id)
  else location.searchParams.delete('project')
  window.history.replaceState(null, '', location)
}

function isVideoUrl(input: string) {
  try {
    const url = new URL(input)
    return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password && [
      'youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be',
      'twitch.tv', 'www.twitch.tv', 'm.twitch.tv', 'clips.twitch.tv',
    ].includes(url.host.toLowerCase())
  } catch {
    return false
  }
}

function App() {
  const [projectId, setProjectId] = useState(activeProjectId)
  const [project, setProject] = useState<Project | null>(null)
  const [projects, setProjects] = useState<ProjectSummary[]>([])
  const [historyLoading, setHistoryLoading] = useState(true)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  const [health, setHealth] = useState<SystemHealth | null>(null)
  const [settings, setSettings] = useState<Settings | null>(null)
  const [url, setUrl] = useState('')
  const [mode, setMode] = useState<ProjectMode>('draft')
  const [maxClips, setMaxClips] = useState<ClipCount>(5)
  const [language, setLanguage] = useState<ClipLanguage>('auto')
  const [formError, setFormError] = useState('')
  const [pollingError, setPollingError] = useState('')
  const [pending, setPending] = useState<'create' | 'retry' | 'render_drafts' | 'discover_more' | null>(null)
  const [showSettings, setShowSettings] = useState(false)
  const [editingClip, setEditingClip] = useState<Clip | null>(null)
  const urlInputRef = useRef<HTMLInputElement | null>(null)

  const projectRunning = project?.status === 'queued' || project?.status === 'running'
  const firstLoad = !!projectId && project?.id !== projectId
  const polling = !!projectId && (firstLoad || projectRunning)

  const refreshHistory = useCallback((signal?: AbortSignal) => {
    const controller = signal ? null : new AbortController()
    const activeSignal = signal ?? controller!.signal
    api.listProjects(activeSignal)
      .then((items) => {
        if (!activeSignal.aborted) setProjects(items)
      })
      .catch(() => {
        // Non-blocking history fetch
      })
      .finally(() => {
        if (!activeSignal.aborted) setHistoryLoading(false)
      })
    return () => controller?.abort()
  }, [])

  const refreshSettings = useCallback((signal?: AbortSignal) => {
    const controller = signal ? null : new AbortController()
    const activeSignal = signal ?? controller!.signal
    api.getSettings(activeSignal)
      .then((loaded) => {
        if (!activeSignal.aborted) setSettings(loaded)
      })
      .catch(() => {})
    return () => controller?.abort()
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    refreshHistory(controller.signal)
    refreshSettings(controller.signal)
    api.getHealth(controller.signal)
      .then((status) => {
        if (!controller.signal.aborted) setHealth(status)
      })
      .catch(() => {})
    return () => controller.abort()
  }, [refreshHistory, refreshSettings])

  useEffect(() => {
    if (!projectId || !polling) return
    const controller = new AbortController()
    let timer: number | undefined

    async function poll(id: string) {
      try {
        const result = await api.getProject(id, controller.signal)
        if (controller.signal.aborted) return
        setProject(result)
        setPollingError('')
        refreshHistory(controller.signal)
        if (result.status === 'ready' || result.status === 'failed') return
      } catch (error) {
        if (controller.signal.aborted) return
        setPollingError((error as Error).message)
        if (error instanceof ApiError && error.status === 404) {
          setProjectQuery(null)
          setProjectId(null)
          setProject(null)
          refreshHistory(controller.signal)
          return
        }
      }
      timer = window.setTimeout(() => void poll(id), 1500)
    }

    void poll(projectId)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [projectId, polling, refreshHistory])

  async function createProject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending || polling) return
    const source = url.trim()
    if (!isVideoUrl(source)) {
      setFormError(source ? 'Masukkan URL video YouTube atau Twitch yang valid.' : 'Masukkan URL video YouTube atau Twitch.')
      return
    }

    setFormError('')
    setPending('create')
    try {
      const created = await api.createProject(source, { maxClips, language, mode })
      setProjectQuery(created.id)
      setProjectId(created.id)
      setProject(created)
      setPollingError('')
      refreshHistory()
    } catch (error) {
      setFormError((error as Error).message)
    } finally {
      setPending(null)
    }
  }

  async function renderSelectedDrafts(draftIds: string[], engine: RenderEngine) {
    if (!project || pending || polling || draftIds.length === 0) return
    setPending('render_drafts')
    setPollingError('')
    try {
      const updated = await api.renderDrafts(project.id, draftIds, engine)
      setProject(updated)
      refreshHistory()
    } catch (error) {
      setPollingError((error as Error).message)
    } finally {
      setPending(null)
    }
  }

  async function discoverMore() {
    if (!project || pending || polling) return
    setPending('discover_more')
    setPollingError('')
    try {
      const updated = await api.discoverMoreDrafts(project.id, 8)
      setProject(updated)
      refreshHistory()
    } catch (error) {
      setPollingError((error as Error).message)
    } finally {
      setPending(null)
    }
  }

  async function mergeSelectedDrafts(draftIds: string[]) {
    if (!project || pending || polling || draftIds.length < 2) return
    setPollingError('')
    const updated = await api.mergeDrafts(project.id, draftIds)
    setProject(updated)
    refreshHistory()
  }

  async function updateSingleDraft(draftId: string, patch: { start_s?: number; end_s?: number; title?: string }) {
    if (!project || pending || polling) return
    setPollingError('')
    const updated = await api.updateDraft(project.id, draftId, patch)
    setProject(updated)
  }

  async function retryProject() {
    if (pending || !project || project.status !== 'failed') return
    setPending('retry')
    setPollingError('')
    try {
      setProject(await api.retryProject(project.id))
      refreshHistory()
    } catch (error) {
      setPollingError((error as Error).message)
    } finally {
      setPending(null)
    }
  }

  function selectProject(id: string) {
    if (id === projectId) return
    setProjectQuery(id)
    setProjectId(id)
    setProject(null)
    setPollingError('')
  }

  function startNewProject() {
    setProjectQuery(null)
    setProjectId(null)
    setProject(null)
    setUrl('')
    setFormError('')
    setPollingError('')
    urlInputRef.current?.focus()
  }

  async function deleteProject(id: string) {
    if (deletingId) return
    setDeletingId(id)
    try {
      await api.deleteProject(id)
      setProjects((prev) => prev.filter((item) => item.id !== id))
      if (projectId === id) {
        setProjectQuery(null)
        setProjectId(null)
        setProject(null)
        setPollingError('')
      }
    } catch (error) {
      setPollingError((error as Error).message)
    } finally {
      setDeletingId(null)
    }
  }

  const systemHealthy = health ? health.ffmpeg && health.ffprobe && health.yt_dlp : null
  const encoderLabel = health?.video_encoder === 'h264_amf' ? 'AMD AMF' : health?.video_encoder === 'libx264' ? 'x264' : null
  const engineLabel = settings?.render_engine === 'remotion'
    ? (encoderLabel ? `Remotion · ${encoderLabel}` : 'Remotion')
    : (encoderLabel ?? 'Siap')

  return (
    <>
      <header className="studio-header">
        <div className="page-width header-content">
          <div className="wordmark"><span className="brand-icon"><Clapperboard size={21} /></span>Cliper <span>Studio</span></div>
          <div className="header-actions">
            {health && (
              <span
                className={`system-badge${systemHealthy ? ' ok' : ' warn'}`}
                title={systemHealthy ? 'FFmpeg, FFprobe & yt-dlp siap' : 'Periksa instalasi FFmpeg / yt-dlp'}
              >
                <Cpu size={14} aria-hidden="true" />
                {systemHealthy ? engineLabel : 'Media belum siap'}
              </span>
            )}
            {projectId && (
              <button className="secondary-button" type="button" onClick={startNewProject}>
                <Plus size={16} /> Proyek Baru
              </button>
            )}
            <button className="secondary-button" type="button" onClick={() => setShowSettings(true)}>
              <Settings2 size={17} />
              <span>Pengaturan</span>
              {settings && !settings.gemini_configured && <span className="settings-dot" aria-label="API key belum diatur" />}
            </button>
          </div>
        </div>
      </header>
      <main className="page-width main-content">
        {settings && !settings.gemini_configured && (
          <div className="api-key-banner" role="status">
            <div className="api-key-banner-text">
              <CircleAlert size={18} aria-hidden="true" />
              <span>API key Gemini belum diatur. Atur di Pengaturan sebelum mulai membuat klip.</span>
            </div>
            <button type="button" className="secondary-button" onClick={() => setShowSettings(true)}>
              Atur API Key
            </button>
          </div>
        )}
        <section className="hero" aria-labelledby="hero-title">
          <StudioArtwork />
          <div className="hero-content">
            <h1 id="hero-title">Dari video panjang<br className="hidden sm:block" /> ke klip vertikal.</h1>
            <p>Ubah video YouTube atau Twitch publik menjadi klip MP4 vertikal pilihan dengan subtitle.</p>
            <form onSubmit={createProject} noValidate>
              <label htmlFor="source-url">URL video YouTube / Twitch</label>
              <div className="source-row">
                <div className="source-input">
                  <Link2 size={18} aria-hidden="true" />
                  <input ref={urlInputRef} id="source-url" type="url" name="url" inputMode="url" placeholder="https://www.youtube.com/watch?v=… atau twitch.tv/videos/…"
                    value={url} aria-invalid={!!formError} aria-describedby={formError ? 'source-error' : undefined}
                    onChange={(event) => { setUrl(event.target.value); setFormError('') }} />
                </div>
                <button className="primary-button" disabled={!!pending || polling}>
                  {pending === 'create' ? <LoaderCircle size={17} className="spinner" /> : <Sparkles size={17} />}
                  {pending === 'create'
                    ? 'Mengantrekan…'
                    : mode === 'draft'
                      ? 'Scan Draft Momen'
                      : 'Buat Klip'}
                </button>
              </div>
              <div className="quick-options-row">
                <div className="clip-count-row">
                  <span id="mode-label" className="clip-count-label">Alur</span>
                  <div className="clip-count-group" role="radiogroup" aria-labelledby="mode-label">
                    {MODE_OPTIONS.map((option) => (
                      <button
                        key={option.id}
                        type="button"
                        role="radio"
                        aria-checked={mode === option.id}
                        className={`clip-count-option${mode === option.id ? ' active' : ''}`}
                        disabled={!!pending || polling}
                        onClick={() => setMode(option.id)}
                      >
                        {option.label}
                      </button>
                    ))}
                  </div>
                </div>
                {mode === 'auto' ? (
                  <div className="clip-count-row">
                    <span id="clip-count-label" className="clip-count-label">Jumlah klip</span>
                    <div className="clip-count-group" role="radiogroup" aria-labelledby="clip-count-label">
                      {CLIP_COUNTS.map((count) => (
                        <button
                          key={count}
                          type="button"
                          role="radio"
                          aria-checked={maxClips === count}
                          className={`clip-count-option${maxClips === count ? ' active' : ''}`}
                          disabled={!!pending || polling}
                          onClick={() => setMaxClips(count)}
                        >
                          {count} klip
                        </button>
                      ))}
                    </div>
                  </div>
                ) : (
                  <span className="draft-mode-hint">Auto 6–15 draft sesuai durasi video · pilih dulu sebelum render</span>
                )}
                <div className="clip-count-row">
                  <span id="language-label" className="clip-count-label">Bahasa</span>
                  <div className="clip-count-group" role="radiogroup" aria-labelledby="language-label">
                    {LANGUAGE_OPTIONS.map((option) => (
                      <button
                        key={option.id}
                        type="button"
                        role="radio"
                        aria-checked={language === option.id}
                        className={`clip-count-option compact${language === option.id ? ' active' : ''}`}
                        disabled={!!pending || polling}
                        onClick={() => setLanguage(option.id)}
                      >
                        {option.label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
              {formError && <p id="source-error" className="error mt-2 text-sm" role="alert">{formError}</p>}
            </form>
          </div>
        </section>
        {project && (
          <div className="source-link">
            {project.thumbnail && (
              <img
                className="source-link-thumb"
                src={project.thumbnail}
                alt=""
                loading="lazy"
                decoding="async"
              />
            )}
            <span className="muted">Sumber</span>
            <a href={project.url} target="_blank" rel="noreferrer">
              {project.source_title ? `${project.source_title}${project.channel_name ? ` — ${project.channel_name}` : ''}` : project.url}
            </a>
          </div>
        )}
        {firstLoad && <p className="muted mt-3 text-sm" role="status">Memuat proyek…</p>}
        <div className="workspace-grid">
          <div className="workspace-sidebar">
            <Progress project={project} pollingError={pollingError} retrying={pending === 'retry'} onRetry={() => void retryProject()} />
            <ProjectHistory
              projects={projects}
              activeId={projectId}
              loading={historyLoading}
              deletingId={deletingId}
              onSelect={selectProject}
              onNewProject={startNewProject}
              onDelete={(id) => void deleteProject(id)}
            />
          </div>
          <Results
            project={project}
            defaultEngine={settings?.render_engine ?? 'ffmpeg'}
            busy={!!pending || polling}
            discoveringMore={pending === 'discover_more' || (polling && project?.job_action === 'discover_more')}
            onEditClip={setEditingClip}
            onRenderDrafts={renderSelectedDrafts}
            onDiscoverMore={discoverMore}
            onMergeDrafts={mergeSelectedDrafts}
            onUpdateDraft={updateSingleDraft}
          />
        </div>
      </main>
      {showSettings && (
        <SettingsDialog
          onClose={() => {
            setShowSettings(false)
            refreshSettings()
          }}
        />
      )}
      {editingClip && (
        <ClipEditorModal
          clip={editingClip}
          onClipUpdated={(updatedClip) => {
            setEditingClip(updatedClip)
            setProject((prev) =>
              prev
                ? { ...prev, clips: prev.clips.map((item) => (item.id === updatedClip.id ? updatedClip : item)) }
                : prev,
            )
          }}
          onClose={() => setEditingClip(null)}
        />
      )}
    </>
  )
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
