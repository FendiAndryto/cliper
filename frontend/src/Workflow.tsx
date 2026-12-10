import { AudioLines, Check, CircleAlert, Copy, Download, Film, Image as ImageIcon, Layers, Link, LoaderCircle, RotateCcw, ScanLine, SlidersHorizontal, Sparkles } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { Clip, Project, RenderEngine, Stage } from './api'
import { copyTextToClipboard, getClipDownloadFilename } from './clipUtils'
import { DraftBoard } from './DraftBoard'

const stageDefinitions = [
  { id: 'download', label: 'Cek video', icon: Link },
  { id: 'transcribe', label: 'Transkripsi', icon: AudioLines },
  { id: 'analyze', label: 'Analisis video', icon: Sparkles },
  { id: 'render', label: 'Buat klip & subtitle', icon: Film },
  { id: 'ready', label: 'Hasil siap', icon: Check },
] satisfies { id: Stage; label: string; icon: typeof Check }[]

export function Progress({ project, pollingError, retrying, onRetry }: {
  project: Project | null
  pollingError: string
  retrying: boolean
  onRetry: () => void
}) {
  const action = project?.job_action ?? 'full'
  const stages = stageDefinitions
    .filter(({ id }) => id !== 'transcribe' || project?.stage === 'transcribe')
    .filter(({ id }) => {
      if (action === 'discover') return id !== 'render'
      if (action === 'discover_more') return id === 'analyze' || id === 'ready'
      if (action === 'render_drafts') return id === 'render' || id === 'ready'
      return true
    })
    .map((stage) => {
      if (action === 'discover' && stage.id === 'analyze') return { ...stage, label: 'Scan draft momen' }
      if (action === 'discover' && stage.id === 'ready') return { ...stage, label: 'Draft siap dikurasi' }
      if (action === 'discover_more' && stage.id === 'analyze') return { ...stage, label: 'Cari momen baru' }
      if (action === 'discover_more' && stage.id === 'ready') return { ...stage, label: 'Draft diperbarui' }
      return stage
    })
  const current = stages.findIndex((stage) => stage.id === project?.stage)
  const failed = project?.status === 'failed'
  const progress = project?.progress ?? 0
  const summary = failed ? 'Gagal' : project?.status === 'ready'
    ? (action === 'discover' || action === 'discover_more' ? 'Draft siap dikurasi' : 'Selesai')
    : project?.status === 'queued' ? 'Dalam antrean'
      : project?.status === 'running' ? (project.stage_detail || stages[current]?.label || 'Memproses') : 'Belum dimulai'

  return (
    <section className="panel progress-panel" aria-labelledby="progress-title">
      <header className="panel-heading">
        <h2 id="progress-title">Progres</h2>
        <span className="percentage">{Math.round(progress)}%</span>
      </header>
      <div className="progress-track" role="progressbar" aria-label="Progres pembuatan klip" aria-valuenow={Math.round(progress)}>
        <div style={{ width: `${progress}%` }} className={failed ? 'progress-fill failed' : 'progress-fill'} />
      </div>
      <p className={failed ? 'error stage-summary' : 'muted stage-summary'} role="status">{summary}</p>
      <ol className="stage-list">
        {stages.map(({ id, label, icon: Icon }, index) => {
          const done = index < current || project?.status === 'ready'
          const active = index === current && !done
          const state = done ? 'done' : active ? (failed ? 'failed' : 'running') : 'waiting'
          return (
            <li key={id} className={`stage ${state}`} aria-current={active ? 'step' : undefined}>
              <span className="stage-icon" aria-hidden="true">
                {done ? <Check size={16} /> : active && failed ? <CircleAlert size={16} /> :
                  active ? <LoaderCircle size={16} className="spinner" /> : <Icon size={16} />}
              </span>
              <span>{label}</span>
              {done && <span className="sr-only">selesai</span>}
            </li>
          )
        })}
      </ol>
      {failed && (
        <div className="failure">
          <p className="error" role="alert">{stages[current]?.label ?? 'Antrean'} gagal. {project.error}</p>
          <button className="secondary-button" type="button" onClick={onRetry} disabled={retrying}>
            {retrying ? <LoaderCircle size={17} className="spinner" /> : <RotateCcw size={17} />}
            {retrying ? 'Mengantrekan…' : 'Coba Lagi'}
          </button>
        </div>
      )}
      {pollingError && <p className="error mt-3 text-sm" role="alert">{pollingError}</p>}
    </section>
  )
}

function timecode(seconds: number) {
  const total = Math.floor(seconds)
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}

const categoryLabels: Record<string, string> = {
  comedy_rage: 'Lucu / Rage',
  education: 'Edukasi',
  debate_hottake: 'Debat / Opini',
  hype_climax: 'Hype / Klimaks',
  storytelling: 'Cerita',
  quotable: 'Quotable',
}

const layoutLabels: Record<string, string> = {
  solo_face_track: 'Face Track',
  podcast_split: 'Split Screen',
  podcast_auto_switch: 'Auto Switch',
  gaming_webcam: 'Gaming Cam',
  blur_fill: 'Blur Fill',
}

function CopyButton({
  text,
  ariaLabel,
  compact = false,
}: {
  text: string
  ariaLabel: string
  compact?: boolean
}) {
  const [status, setStatus] = useState<'idle' | 'copied' | 'failed'>('idle')

  useEffect(() => {
    if (status === 'idle') return
    const timer = window.setTimeout(() => setStatus('idle'), 2000)
    return () => window.clearTimeout(timer)
  }, [status])

  async function handleCopy() {
    const ok = await copyTextToClipboard(text)
    setStatus(ok ? 'copied' : 'failed')
  }

  return (
    <button
      type="button"
      className={`copy-button${compact ? ' icon-only' : ''}${status === 'copied' ? ' copied' : ''}`}
      aria-label={ariaLabel}
      title={status === 'copied' ? 'Tersalin' : ariaLabel}
      onClick={() => void handleCopy()}
    >
      {status === 'copied' ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
      {!compact && (
        <span aria-live="polite">
          {status === 'copied' ? 'Tersalin' : status === 'failed' ? 'Gagal' : 'Salin'}
        </span>
      )}
      {compact && <span className="sr-only" aria-live="polite">{status === 'copied' ? 'Tersalin' : ''}</span>}
    </button>
  )
}

function ClipCard({ clip, onEdit }: { clip: Clip; onEdit: (clip: Clip) => void }) {
  const [safeZone, setSafeZone] = useState(false)
  const categoryLabel = clip.category ? (categoryLabels[clip.category] ?? clip.category) : null
  const layoutLabel = clip.layout_mode ? (layoutLabels[clip.layout_mode] ?? clip.layout_mode) : null
  const socialCaption = clip.social_caption?.trim() || ''
  const reasoning = clip.reasoning?.trim() || ''
  const captionText = socialCaption || reasoning
  const showReasoning = Boolean(reasoning && socialCaption && reasoning !== socialCaption)
  const downloadFilename = getClipDownloadFilename(clip)
  const scoreMetrics = [
    { label: 'Hook', value: clip.viral_score?.hook },
    { label: 'Pacing', value: clip.viral_score?.pacing },
    { label: 'Value', value: clip.viral_score?.value_or_emotion },
  ].filter((metric): metric is { label: string; value: number } => typeof metric.value === 'number')

  return (
    <article className="clip-card">
      <div className="clip-player">
        <video
          src={clip.play_url}
          poster={clip.thumbnail_url ?? undefined}
          controls
          playsInline
          preload="metadata"
          aria-label={clip.title}
        />
        {safeZone && <div className="safe-area" aria-hidden="true" />}
        <button type="button" className="icon-button overlay-toggle" aria-label="Zona aman" aria-pressed={safeZone}
          title="Zona aman" onClick={() => setSafeZone(!safeZone)}><ScanLine size={17} /></button>
      </div>
      <div className="clip-details">
        {(categoryLabel || layoutLabel) && (
          <div className="clip-badges">
            {categoryLabel && <span className="clip-badge category">{categoryLabel}</span>}
            {layoutLabel && <span className="clip-badge">{layoutLabel}</span>}
          </div>
        )}
        <div className="clip-title-row">
          <h3>{clip.title}</h3>
          <CopyButton text={clip.title} ariaLabel={`Salin judul ${clip.title}`} compact />
        </div>
        {showReasoning && <p className="clip-reason">{reasoning}</p>}
        {captionText && (
          <div className="clip-caption-box">
            <div className="clip-caption-header">
              <span className="clip-caption-label">Caption</span>
              <CopyButton text={captionText} ariaLabel={`Salin caption ${clip.title}`} />
            </div>
            <p className="clip-caption-text">{captionText}</p>
          </div>
        )}
        <div className="clip-footer">
          {scoreMetrics.length > 0 && (
            <div className="score-breakdown" aria-label="Rincian skor viral">
              {scoreMetrics.map(({ label, value }) => (
                <span key={label} className="score-chip">
                  {label} <strong>{Math.round(value)}</strong>
                </span>
              ))}
            </div>
          )}
          <div className="clip-meta"><span>{timecode(clip.start_s)} – {timecode(clip.end_s)}</span><span className="clip-score">Skor {Math.round(clip.score)}</span></div>
          <div className="clip-actions">
            <button
              type="button"
              className="secondary-button clip-edit-btn"
              onClick={() => onEdit(clip)}
              aria-label={`Edit klip ${clip.title}`}
            >
              <SlidersHorizontal size={15} /> Edit
            </button>
            <a
              className="secondary-button clip-download"
              href={clip.download_url}
              download={downloadFilename}
              aria-label={`Unduh MP4 ${clip.title}`}
              title={downloadFilename}
            >
              <Download size={16} /> Unduh MP4
            </a>
          </div>
          {clip.thumbnail_download_url && (
            <a
              className="secondary-button clip-cover-download"
              href={clip.thumbnail_download_url}
              download={downloadFilename.replace(/\.mp4$/i, ' - Cover.jpg')}
              aria-label={`Unduh Cover 9:16 ${clip.title}`}
              title="Unduh Cover Thumbnail 9:16 (JPG)"
            >
              <ImageIcon size={15} /> Unduh Cover JPG
            </a>
          )}
        </div>
      </div>
    </article>
  )
}

export function Results({
  project,
  defaultEngine,
  busy,
  discoveringMore,
  onEditClip,
  onRenderDrafts,
  onDiscoverMore,
  onMergeDrafts,
  onUpdateDraft,
}: {
  project: Project | null
  defaultEngine: RenderEngine
  busy: boolean
  discoveringMore: boolean
  onEditClip: (clip: Clip) => void
  onRenderDrafts: (draftIds: string[], engine: RenderEngine) => Promise<void>
  onDiscoverMore: () => Promise<void>
  onMergeDrafts: (draftIds: string[]) => Promise<void>
  onUpdateDraft: (draftId: string, patch: { start_s?: number; end_s?: number; title?: string }) => Promise<void>
}) {
  const clips = [...(project?.clips ?? [])].sort((a, b) => b.score - a.score)
  const drafts = project?.drafts ?? []
  const hasDrafts = drafts.length > 0 || project?.mode === 'draft'
  const [activeTab, setActiveTab] = useState<'drafts' | 'clips'>('clips')
  const prevProjectId = useRef<string | null>(null)
  const prevJobAction = useRef<string | undefined>(undefined)
  const prevStatus = useRef<string | undefined>(undefined)

  useEffect(() => {
    const pid = project?.id ?? null
    const action = project?.job_action
    const status = project?.status

    if (pid !== prevProjectId.current) {
      prevProjectId.current = pid
      prevJobAction.current = action
      prevStatus.current = status
      if (project) {
        const shouldShowDrafts =
          (project.mode === 'draft' && clips.length === 0)
          || (drafts.length > 0 && clips.length === 0)
        setActiveTab(shouldShowDrafts ? 'drafts' : 'clips')
      } else {
        setActiveTab('clips')
      }
      return
    }

    if (status === 'ready' && prevStatus.current !== 'ready') {
      if (action === 'discover' || action === 'discover_more') {
        setActiveTab('drafts')
      } else if (action === 'render_drafts' && clips.length > 0) {
        setActiveTab('clips')
      }
    }
    prevJobAction.current = action
    prevStatus.current = status
  }, [project, clips.length, drafts.length])

  const emptyClipsText = project?.status === 'ready'
    ? (drafts.length > 0
      ? 'Belum ada klip yang dirender. Pilih draft momen yang kamu suka di tab Draft Momen lalu klik Generate.'
      : 'Tidak ada momen yang memenuhi kriteria pada video ini.')
    : project?.status === 'failed'
      ? 'Belum ada klip yang selesai. Coba jalankan ulang proyek ini.'
      : 'Klip yang selesai dirender akan muncul di sini.'

  function handleOpenClip(clipId: string) {
    const match = clips.find((c) => c.id === clipId)
    setActiveTab('clips')
    if (match) onEditClip(match)
  }

  return (
    <section className="panel results-panel" aria-labelledby="results-title">
      <header className="panel-heading results-header-row">
        <div className="results-title-group">
          <h2 id="results-title">
            {hasDrafts && activeTab === 'drafts' ? 'Draft Momen' : 'Hasil Klip'}
          </h2>
          {!hasDrafts && clips.length > 0 && <span className="muted text-sm" role="status">{clips.length} klip</span>}
        </div>

        {hasDrafts && (
          <div className="workspace-tabs" role="tablist" aria-label="Tampilan proyek">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'drafts'}
              className={`workspace-tab${activeTab === 'drafts' ? ' active' : ''}`}
              onClick={() => setActiveTab('drafts')}
            >
              <Layers size={14} aria-hidden="true" />
              <span>Draft Momen</span>
              <span className="workspace-tab-count">{drafts.length}</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'clips'}
              className={`workspace-tab${activeTab === 'clips' ? ' active' : ''}`}
              onClick={() => setActiveTab('clips')}
            >
              <Film size={14} aria-hidden="true" />
              <span>Hasil Klip</span>
              <span className="workspace-tab-count">{clips.length}</span>
            </button>
          </div>
        )}
      </header>

      {hasDrafts && activeTab === 'drafts' && project ? (
        <DraftBoard
          project={project}
          defaultEngine={defaultEngine}
          busy={busy}
          discoveringMore={discoveringMore}
          onRenderDrafts={onRenderDrafts}
          onDiscoverMore={onDiscoverMore}
          onMergeDrafts={onMergeDrafts}
          onUpdateDraft={onUpdateDraft}
          onOpenClip={handleOpenClip}
        />
      ) : clips.length > 0 ? (
        <div className="clip-grid">{clips.map((clip) => <ClipCard key={clip.id} clip={clip} onEdit={onEditClip} />)}</div>
      ) : (
        <div className="empty-results" role="status">
          <span className="empty-icon"><Film size={24} aria-hidden="true" /></span>
          <p>{emptyClipsText}</p>
          {drafts.length > 0 && (
            <button type="button" className="secondary-button" onClick={() => setActiveTab('drafts')}>
              <Layers size={15} /> Buka Daftar Draft ({drafts.length})
            </button>
          )}
        </div>
      )}
    </section>
  )
}
