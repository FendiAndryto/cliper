import {
  Check,
  Download,
  Eye,
  Film,
  Grid,
  Image as ImageIcon,
  LoaderCircle,
  Music,
  Pause,
  Play,
  RotateCcw,
  RotateCw,
  Save,
  ScanLine,
  SlidersHorizontal,
  Sparkles,
  Square,
  Trash2,
  Type,
  Upload,
  Volume2,
  X,
} from 'lucide-react'
import { type ChangeEvent, useEffect, useMemo, useRef, useState } from 'react'
import {
  api,
  type AudioTrack,
  type Clip,
  type ClipEditPlan,
  type LayoutMode,
  type SubtitlePreset,
  type WatermarkPosition,
} from './api'
import {
  cycleEmphasis,
  findActiveCaptionGroup,
  formatSecondsPrecise,
  groupPreviewWords,
} from './clipEditorUtils'
import { getClipDownloadFilename } from './clipUtils'
import {
  COVER_ACCENTS,
  COVER_TEMPLATES,
  exportCoverJpegBlob,
  renderCoverToCanvas,
  type CoverAccentId,
  type CoverRenderOptions,
  type CoverTemplate,
} from './coverCanvas'

const CATEGORY_KICKERS: Record<string, string> = {
  quote: 'QUOTE',
  insight: 'INSIGHT',
  podcast_insight: 'INSIGHT',
  debate: 'DEBATE',
  debate_hottake: 'HOT TAKE',
  story: 'STORY',
  storytelling: 'STORY',
  humor: 'LUCU',
  comedy: 'LUCU',
  reaction: 'REAKSI',
  educational: 'EDUKASI',
  education: 'EDUKASI',
  dramatic: 'MOMEN',
  gaming: 'GAMING',
}

function defaultAccentForTheme(theme?: string | null): CoverAccentId {
  if (theme === 'cool_studio') return 'cyan'
  if (theme === 'neutral_dark') return 'indigo'
  if (theme === 'warm_studio' || theme === 'bright_daylight') return 'gold'
  return 'gold'
}

const PRESET_OPTIONS: { id: SubtitlePreset; label: string; desc: string }[] = [
  { id: 'bold_viral', label: 'Bold Viral', desc: 'Tebal, kapital, efek pop-in' },
  { id: 'clean_editorial', label: 'Clean Editorial', desc: 'Rapi, modern, mudah dibaca' },
  { id: 'minimal_cinematic', label: 'Minimal Cinematic', desc: 'Tipis, tenang, sinematik' },
]

const LAYOUT_OPTIONS: { id: LayoutMode; label: string }[] = [
  { id: 'solo_face_track', label: 'Face Track' },
  { id: 'podcast_auto_switch', label: 'Auto Switch' },
  { id: 'podcast_split', label: 'Split Screen' },
  { id: 'gaming_webcam', label: 'Gaming Cam' },
  { id: 'blur_fill', label: 'Blur Fill' },
]

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable
}

export function ClipEditorModal({
  clip: initialClip,
  onClipUpdated,
  onClose,
}: {
  clip: Clip
  onClipUpdated: (clip: Clip) => void
  onClose: () => void
}) {
  const [clip, setClip] = useState<Clip>(initialClip)
  const [plan, setPlan] = useState<ClipEditPlan | null>(null)
  const [sourceDuration, setSourceDuration] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState<'save' | 'export' | 'thumb' | null>(null)
  const [statusMessage, setStatusMessage] = useState('')
  const [activeTab, setActiveTab] = useState<'style' | 'subtitle' | 'thumbnail'>('style')

  const [playing, setPlaying] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [videoDuration, setVideoDuration] = useState(0)
  const [safeZone, setSafeZone] = useState(false)
  const [liveOverlay, setLiveOverlay] = useState(false)
  const [bgmTracks, setBgmTracks] = useState<AudioTrack[]>([])
  const [uploadingBgm, setUploadingBgm] = useState(false)
  const [previewingBgm, setPreviewingBgm] = useState(false)

  const [coverTemplate, setCoverTemplate] = useState<CoverTemplate>('bold_podcast')
  const [coverHeadline, setCoverHeadline] = useState('')
  const [coverKicker, setCoverKicker] = useState('')
  const [coverAccent, setCoverAccent] = useState<CoverAccentId>('gold')
  const [coverShowWatermark, setCoverShowWatermark] = useState(true)
  const [showGridGuide, setShowGridGuide] = useState(true)
  const [videoFrameTick, setVideoFrameTick] = useState(0)

  const videoRef = useRef<HTMLVideoElement | null>(null)
  const coverCanvasRef = useRef<HTMLCanvasElement | null>(null)
  const bgmAudioRef = useRef<HTMLAudioElement | null>(null)
  const bgmInputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setError('')
    api.getClipPlan(initialClip.id, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return
        setPlan(res.plan)
        setSourceDuration(res.source_duration)
        if (res.clip) setClip(res.clip)
        setCoverHeadline((res.plan.hook_overlay.text || res.plan.title || '').trim())
        setCoverKicker(CATEGORY_KICKERS[res.plan.category ?? ''] ?? '')
        setCoverAccent(defaultAccentForTheme(res.plan.captions.color_theme))
        setCoverShowWatermark(Boolean(res.plan.branding?.watermark_text?.trim()))
      })
      .catch((failure: Error) => {
        if (!controller.signal.aborted) setError(failure.message)
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    api.getAudioLibrary(controller.signal)
      .then((library) => {
        if (!controller.signal.aborted) setBgmTracks(library.bgm)
      })
      .catch(() => { /* library optional if endpoint temporarily unavailable */ })
    return () => {
      controller.abort()
      bgmAudioRef.current?.pause()
    }
  }, [initialClip.id])

  // 60fps synced playback timer while playing
  useEffect(() => {
    if (!playing) return
    let rafId = 0
    const tick = () => {
      if (videoRef.current) {
        setCurrentTime(videoRef.current.currentTime)
      }
      rafId = window.requestAnimationFrame(tick)
    }
    rafId = window.requestAnimationFrame(tick)
    return () => window.cancelAnimationFrame(rafId)
  }, [playing])

  // Keyboard shortcuts: Space (play/pause), J/L (-/+ 2s), S (safe zone)
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (isEditableTarget(event.target)) return
      const key = event.key.toLowerCase()
      if (key === ' ') {
        event.preventDefault()
        const video = videoRef.current
        if (!video) return
        if (video.paused) void video.play()
        else video.pause()
      } else if (key === 'j') {
        event.preventDefault()
        seekBy(-2)
      } else if (key === 'l') {
        event.preventDefault()
        seekBy(2)
      } else if (key === 's') {
        event.preventDefault()
        setSafeZone((prev) => !prev)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  function seekTo(seconds: number) {
    const video = videoRef.current
    if (!video) return
    const maxT = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : videoDuration
    const clamped = Math.max(0, Math.min(maxT || seconds, seconds))
    video.currentTime = clamped
    setCurrentTime(clamped)
  }

  function seekBy(delta: number) {
    const video = videoRef.current
    if (!video) return
    seekTo(video.currentTime + delta)
  }

  function togglePlay() {
    const video = videoRef.current
    if (!video) return
    if (video.paused) void video.play()
    else video.pause()
  }

  function stopBgmPreview() {
    if (bgmAudioRef.current) {
      bgmAudioRef.current.pause()
      bgmAudioRef.current.currentTime = 0
    }
    setPreviewingBgm(false)
  }

  function toggleBgmPreview(trackId: string | null) {
    if (!trackId) return
    const track = bgmTracks.find((item) => item.id === trackId)
    if (!track) return
    if (previewingBgm && bgmAudioRef.current) {
      stopBgmPreview()
      return
    }
    if (!bgmAudioRef.current) {
      bgmAudioRef.current = new Audio()
      bgmAudioRef.current.loop = true
      bgmAudioRef.current.onended = () => setPreviewingBgm(false)
    }
    bgmAudioRef.current.src = track.url
    bgmAudioRef.current.volume = Math.min(1, Math.max(0.15, (plan?.audio.bgm_volume ?? 0.12) * 3))
    void bgmAudioRef.current.play()
      .then(() => setPreviewingBgm(true))
      .catch(() => setPreviewingBgm(false))
  }

  async function handleBgmUpload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file || uploadingBgm) return
    setUploadingBgm(true)
    setError('')
    try {
      const uploaded = await api.uploadBgm(file)
      setBgmTracks((prev) => [...prev.filter((item) => item.id !== uploaded.id), uploaded])
      stopBgmPreview()
      mutatePlan((prev) => ({
        ...prev,
        audio: { ...prev.audio, bgm_track: uploaded.id },
      }), false)
      setStatusMessage(`BGM "${uploaded.label}" ditambahkan`)
    } catch (failure) {
      setError((failure as Error).message)
    } finally {
      setUploadingBgm(false)
    }
  }

  function mutatePlan(updater: (prev: ClipEditPlan) => ClipEditPlan, enablePreview = true) {
    setPlan((prev) => (prev ? updater(prev) : prev))
    setDirty(true)
    setStatusMessage('')
    if (enablePreview) setLiveOverlay(true)
  }

  async function savePlan(): Promise<ClipEditPlan | null> {
    if (!plan || busy) return null
    if (plan.source_end <= plan.source_start) {
      setError('Waktu akhir harus lebih besar dari waktu mulai.')
      return null
    }
    setBusy('save')
    setError('')
    setStatusMessage('Menyimpan perubahan…')
    try {
      const updated = await api.updateClipPlan(plan.clip_id, plan)
      setPlan(updated.plan)
      if (updated.clip) {
        setClip(updated.clip)
        onClipUpdated(updated.clip)
      }
      setDirty(false)
      setStatusMessage('Plan tersimpan')
      return updated.plan
    } catch (failure) {
      setError((failure as Error).message)
      setStatusMessage('')
      return null
    } finally {
      setBusy(null)
    }
  }

  async function exportMp4() {
    if (!plan || busy) return
    if (plan.source_end <= plan.source_start) {
      setError('Waktu akhir harus lebih besar dari waktu mulai.')
      return
    }
    setBusy('export')
    setError('')
    setStatusMessage('Menyimpan & merender ulang MP4…')
    try {
      let currentPlan = plan
      if (dirty) {
        const saved = await api.updateClipPlan(plan.clip_id, plan)
        currentPlan = saved.plan
        setPlan(saved.plan)
        setDirty(false)
      }
      const exported = await api.exportClip(currentPlan.clip_id)
      setPlan(exported.plan)
      if (exported.clip) {
        setClip(exported.clip)
        onClipUpdated(exported.clip)
      }
      setLiveOverlay(false)
      setStatusMessage('MP4 terbaru siap diputar & diunduh!')
    } catch (failure) {
      setError((failure as Error).message)
      setStatusMessage('')
    } finally {
      setBusy(null)
    }
  }

  const wordGroups = useMemo(
    () => (plan ? groupPreviewWords(plan.captions.words) : []),
    [plan],
  )
  const activeCaption = useMemo(
    () => (liveOverlay ? findActiveCaptionGroup(wordGroups, currentTime) : null),
    [liveOverlay, wordGroups, currentTime],
  )

  const showHookPreview = Boolean(
    liveOverlay
    && plan?.hook_overlay.enabled
    && plan.hook_overlay.text.trim()
    && currentTime <= Math.max(0.2, plan.hook_overlay.duration_sec),
  )

  const branding = plan?.branding ?? {
    watermark_text: '',
    watermark_position: 'top_center' as WatermarkPosition,
    source_credit_text: '',
  }

  const showWatermarkPreview = Boolean(
    liveOverlay
    && branding.watermark_text?.trim()
    && (branding.watermark_position === 'anti_theft' || !showHookPreview),
  )

  const isCurrentShotSplit = Boolean(
    plan && (
      (plan.layout.mode === 'podcast_split'
        && (!plan.layout.split_windows || plan.layout.split_windows.some((w) => currentTime >= w.start && currentTime <= w.end)))
      || (plan.layout.mode === 'podcast_auto_switch'
        && plan.layout.split_windows?.some((w) => currentTime >= w.start && currentTime <= w.end))
    ),
  )

  const clipDuration = plan ? Math.max(0, plan.source_end - plan.source_start) : 0
  const downloadFilename = getClipDownloadFilename(clip)

  const coverOptions = useMemo<CoverRenderOptions>(() => ({
    template: coverTemplate,
    headline: coverHeadline,
    kicker: coverKicker,
    accentId: coverAccent,
    watermarkText: branding.watermark_text ?? '',
    showWatermark: coverShowWatermark,
  }), [coverTemplate, coverHeadline, coverKicker, coverAccent, branding.watermark_text, coverShowWatermark])

  useEffect(() => {
    if (activeTab !== 'thumbnail') return
    const canvas = coverCanvasRef.current
    if (!canvas) return
    renderCoverToCanvas(canvas, videoRef.current, coverOptions)
  }, [activeTab, currentTime, videoFrameTick, coverOptions])

  function openThumbnailTab() {
    setActiveTab('thumbnail')
    const video = videoRef.current
    if (video && video.currentTime < 0.25 && plan) {
      const hookSkip = plan.hook_overlay.enabled ? (plan.hook_overlay.duration_sec || 0) + 0.6 : 1.0
      const dur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : clipDuration
      if (dur > 1.5) {
        seekTo(Math.min(Math.max(1.0, hookSkip), dur * 0.7))
      }
    }
  }

  async function saveCustomCover() {
    if (!plan || busy) return
    const video = videoRef.current
    if (video && !video.paused) video.pause()
    setBusy('thumb')
    setError('')
    setStatusMessage('Menyimpan cover thumbnail 9:16…')
    try {
      const blob = await exportCoverJpegBlob(video, coverOptions)
      const updated = await api.uploadClipThumbnail(clip.id, blob)
      if (updated.clip) {
        setClip(updated.clip)
        onClipUpdated(updated.clip)
      }
      setStatusMessage('Cover 9:16 berhasil disimpan ke klip!')
    } catch (failure) {
      setError((failure as Error).message)
      setStatusMessage('')
    } finally {
      setBusy(null)
    }
  }

  async function downloadCustomCover() {
    if (!plan || busy) return
    setError('')
    try {
      const blob = await exportCoverJpegBlob(videoRef.current, coverOptions)
      const objectUrl = URL.createObjectURL(blob)
      const baseName = downloadFilename.replace(/\.mp4$/i, '')
      const link = document.createElement('a')
      link.href = objectUrl
      link.download = `${baseName} - Cover.jpg`
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1500)
      setStatusMessage('Cover JPG (1080×1920) diunduh!')
    } catch (failure) {
      setError((failure as Error).message)
    }
  }

  async function regenerateAutoCover() {
    if (!plan || busy) return
    setBusy('thumb')
    setError('')
    setStatusMessage('Memilih frame wajah tertajam secara otomatis…')
    try {
      const updated = await api.regenerateAutoThumbnail(clip.id)
      if (updated.clip) {
        setClip(updated.clip)
        onClipUpdated(updated.clip)
      }
      setStatusMessage('Cover otomatis berhasil diperbarui!')
    } catch (failure) {
      setError((failure as Error).message)
      setStatusMessage('')
    } finally {
      setBusy(null)
    }
  }

  function nudgeTrim(field: 'source_start' | 'source_end', delta: number) {
    mutatePlan((prev) => {
      const maxDur = sourceDuration ?? prev.source_end + 60
      let nextStart = prev.source_start
      let nextEnd = prev.source_end
      if (field === 'source_start') {
        nextStart = Math.max(0, Math.min(prev.source_end - 2, Number((prev.source_start + delta).toFixed(2))))
      } else {
        nextEnd = Math.min(maxDur, Math.max(prev.source_start + 2, Number((prev.source_end + delta).toFixed(2))))
      }
      return { ...prev, source_start: nextStart, source_end: nextEnd }
    }, false)
  }

  return (
    <dialog
      className="editor-dialog"
      ref={(dialog) => { if (dialog && !dialog.open) dialog.showModal() }}
      onClose={onClose}
      onCancel={(event) => { if (busy) event.preventDefault() }}
      aria-labelledby="editor-title"
    >
      <header className="editor-header">
        <div className="editor-title-block">
          <h2 id="editor-title">Editor Klip 9:16</h2>
          <span className="editor-shortcuts" aria-label="Pintasan keyboard">
            <kbd>Space</kbd> Play · <kbd>J</kbd>/<kbd>L</kbd> ±2d · <kbd>S</kbd> Zona aman
          </span>
        </div>
        <button
          type="button"
          className="icon-button"
          onClick={onClose}
          disabled={!!busy}
          aria-label="Tutup editor"
        >
          <X size={19} />
        </button>
      </header>

      {loading && <p className="muted p-4" role="status">Memuat rencana klip…</p>}
      {error && <p className="error editor-error" role="alert">{error}</p>}

      {plan && (
        <>
          <div className="editor-body">
            {/* Left: Synced 9:16 Live Preview Player */}
            <section className="editor-preview-col" aria-label="Preview klip 9:16">
              <div className="editor-stage">
                <video
                  key={clip.play_url}
                  ref={videoRef}
                  src={clip.play_url}
                  poster={clip.thumbnail_url ?? undefined}
                  crossOrigin="anonymous"
                  playsInline
                  preload="auto"
                  onClick={togglePlay}
                  onPlay={() => setPlaying(true)}
                  onPause={() => setPlaying(false)}
                  onEnded={() => setPlaying(false)}
                  onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
                  onSeeked={() => setVideoFrameTick((t) => t + 1)}
                  onLoadedData={() => setVideoFrameTick((t) => t + 1)}
                  onLoadedMetadata={(e) => setVideoDuration(e.currentTarget.duration || clipDuration)}
                />

                {activeTab === 'thumbnail' && (
                  <>
                    <canvas
                      ref={coverCanvasRef}
                      className="cover-preview-canvas"
                      onClick={togglePlay}
                      aria-label="Pratinjau live cover thumbnail 9:16"
                    />
                    {showGridGuide && (
                      <div className="cover-grid-guide" aria-hidden="true">
                        <div className="cover-grid-3x4">
                          <span>Crop Profil 3:4</span>
                        </div>
                      </div>
                    )}
                  </>
                )}

                {liveOverlay && activeTab !== 'thumbnail' && (
                  <div className="editor-overlay-layer" aria-hidden="true">
                    {branding.source_credit_text?.trim() && (
                      <div className="preview-credit">{branding.source_credit_text}</div>
                    )}
                    {showHookPreview && (
                      <div className={`preview-hook ${plan.captions.preset}`}>
                        {plan.captions.preset === 'bold_viral'
                          ? plan.hook_overlay.text.toUpperCase()
                          : plan.hook_overlay.text}
                      </div>
                    )}
                    {showWatermarkPreview && (
                      <div
                        className={`preview-watermark ${branding.watermark_position}${plan.layout.mode === 'podcast_split' ? ' split' : ''}`}
                      >
                        {branding.watermark_text}
                      </div>
                    )}
                    {activeCaption && (
                      <div
                        className={`preview-caption ${plan.captions.preset}${isCurrentShotSplit ? ' split-center' : ''}`}
                      >
                        {activeCaption.group.words.map((word, idx) => {
                          const isActive = idx === activeCaption.activeIndex
                          const text = plan.captions.preset === 'bold_viral' ? word.word.toUpperCase() : word.word
                          return (
                            <span
                              key={`${word.start}-${idx}`}
                              className={`preview-word${isActive ? ' active' : ''}${word.emphasis !== 'none' ? ` emp-${word.emphasis}` : ''}`}
                            >
                              {text}{' '}
                            </span>
                          )
                        })}
                      </div>
                    )}
                  </div>
                )}

                {safeZone && <div className="safe-area" aria-hidden="true" />}
              </div>

              <div className="editor-transport">
                <input
                  type="range"
                  className="editor-scrubber"
                  min={0}
                  max={videoDuration || clipDuration || 1}
                  step={0.05}
                  value={Math.min(currentTime, videoDuration || clipDuration || 1)}
                  aria-label="Posisi putar klip"
                  onChange={(e) => seekTo(Number(e.target.value))}
                />
                <div className="editor-transport-row">
                  <div className="editor-transport-buttons">
                    <button type="button" className="transport-btn" onClick={() => seekBy(-2)} title="Mundur 2 detik (J)" aria-label="Mundur 2 detik">
                      <RotateCcw size={15} />
                    </button>
                    <button type="button" className="transport-btn primary" onClick={togglePlay} title="Putar / Jeda (Space)" aria-label={playing ? 'Jeda' : 'Putar'}>
                      {playing ? <Pause size={16} /> : <Play size={16} />}
                    </button>
                    <button type="button" className="transport-btn" onClick={() => seekBy(2)} title="Maju 2 detik (L)" aria-label="Maju 2 detik">
                      <RotateCw size={15} />
                    </button>
                    <span className="editor-timecode">
                      {formatSecondsPrecise(currentTime)} / {formatSecondsPrecise(videoDuration || clipDuration)}
                    </span>
                  </div>
                  <div className="editor-transport-toggles">
                    <button
                      type="button"
                      className={`transport-chip${liveOverlay ? ' active' : ''}`}
                      aria-pressed={liveOverlay}
                      onClick={() => setLiveOverlay((v) => !v)}
                      title="Simulasikan perubahan teks/style secara langsung di atas video"
                    >
                      <Eye size={14} /> Simulasi
                    </button>
                    <button
                      type="button"
                      className={`transport-chip${safeZone ? ' active' : ''}`}
                      aria-pressed={safeZone}
                      onClick={() => setSafeZone((v) => !v)}
                      title="Tampilkan garis zona aman Shorts/TikTok/Reels (S)"
                    >
                      <ScanLine size={14} /> Zona aman
                    </button>
                  </div>
                </div>
              </div>
            </section>

            {/* Right: Interactive Controls Panel */}
            <section className="editor-controls-col" aria-label="Kontrol penyuntingan klip">
              <div className="editor-tabs" role="tablist">
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === 'style'}
                  className={`editor-tab${activeTab === 'style' ? ' active' : ''}`}
                  onClick={() => setActiveTab('style')}
                >
                  <SlidersHorizontal size={15} /> Style &amp; Layout
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === 'subtitle'}
                  className={`editor-tab${activeTab === 'subtitle' ? ' active' : ''}`}
                  onClick={() => setActiveTab('subtitle')}
                >
                  <Type size={15} /> Subtitle ({plan.captions.words.length})
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === 'thumbnail'}
                  className={`editor-tab${activeTab === 'thumbnail' ? ' active' : ''}`}
                  onClick={openThumbnailTab}
                >
                  <ImageIcon size={15} /> Thumbnail
                </button>
              </div>

              {activeTab === 'style' ? (
                <div className="editor-tab-panel">
                  <div className="editor-field">
                    <label htmlFor="edit-clip-title">Judul klip (juga dipakai sebagai nama file MP4)</label>
                    <input
                      id="edit-clip-title"
                      type="text"
                      value={plan.title}
                      onChange={(e) => mutatePlan((prev) => ({ ...prev, title: e.target.value }), false)}
                    />
                  </div>

                  <div className="editor-field">
                    <label htmlFor="edit-clip-caption">Caption sosmed</label>
                    <textarea
                      id="edit-clip-caption"
                      rows={3}
                      value={plan.social_caption ?? ''}
                      onChange={(e) => mutatePlan((prev) => ({ ...prev, social_caption: e.target.value }), false)}
                    />
                  </div>

                  <div className="editor-field">
                    <span className="editor-label">Preset subtitle</span>
                    <div className="preset-grid">
                      {PRESET_OPTIONS.map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          className={`preset-card${plan.captions.preset === opt.id ? ' active' : ''}`}
                          onClick={() =>
                            mutatePlan((prev) => ({
                              ...prev,
                              captions: { ...prev.captions, preset: opt.id },
                            }))
                          }
                        >
                          <strong>{opt.label}</strong>
                          <span>{opt.desc}</span>
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="editor-field">
                    <span className="editor-label">Layout framing</span>
                    <div className="layout-pill-group">
                      {LAYOUT_OPTIONS.map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          className={`layout-pill${plan.layout.mode === opt.id ? ' active' : ''}`}
                          onClick={() =>
                            mutatePlan((prev) => ({
                              ...prev,
                              layout: { ...prev.layout, mode: opt.id },
                            }))
                          }
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                    {plan.layout.mode === 'podcast_auto_switch' && (
                      <p className="muted text-xs">
                        Kamera otomatis cut tegas ke pembicara aktif (lip tracking) &amp; jadi split-screen saat crosstalk.
                      </p>
                    )}
                  </div>

                  <div className="editor-field-box">
                    <label className="editor-checkbox">
                      <input
                        type="checkbox"
                        checked={plan.hook_overlay.enabled}
                        onChange={(e) =>
                          mutatePlan((prev) => ({
                            ...prev,
                            hook_overlay: {
                              ...prev.hook_overlay,
                              enabled: e.target.checked,
                              duration_sec: e.target.checked ? (prev.hook_overlay.duration_sec || 3.0) : 0.0,
                            },
                          }))
                        }
                      />
                      <span>Hook Banner di awal video</span>
                    </label>
                    {plan.hook_overlay.enabled && (
                      <div className="editor-inline-row">
                        <input
                          type="text"
                          value={plan.hook_overlay.text}
                          maxLength={60}
                          placeholder="Teks hook singkat (3–5 kata)"
                          aria-label="Teks hook banner"
                          onChange={(e) =>
                            mutatePlan((prev) => ({
                              ...prev,
                              hook_overlay: { ...prev.hook_overlay, text: e.target.value },
                            }))
                          }
                        />
                        <input
                          type="number"
                          className="editor-small-num"
                          min={1}
                          max={6}
                          step={0.5}
                          value={plan.hook_overlay.duration_sec}
                          aria-label="Durasi hook banner (detik)"
                          onChange={(e) =>
                            mutatePlan((prev) => ({
                              ...prev,
                              hook_overlay: {
                                ...prev.hook_overlay,
                                duration_sec: Math.max(0.5, Math.min(6, Number(e.target.value) || 3)),
                              },
                            }))
                          }
                        />
                      </div>
                    )}
                  </div>

                  <div className="editor-toggle-grid">
                    <label className="editor-checkbox">
                      <input
                        type="checkbox"
                        checked={plan.pacing.jump_cut_enabled}
                        onChange={(e) =>
                          mutatePlan((prev) => ({
                            ...prev,
                            pacing: { ...prev.pacing, jump_cut_enabled: e.target.checked },
                          }), false)
                        }
                      />
                      <span>Auto Jump-Cut jeda hening</span>
                    </label>
                    <label className="editor-checkbox">
                      <input
                        type="checkbox"
                        checked={plan.audio.voice_clarity && plan.audio.normalize_lufs !== null}
                        onChange={(e) =>
                          mutatePlan((prev) => ({
                            ...prev,
                            audio: {
                              ...prev.audio,
                              voice_clarity: e.target.checked,
                              normalize_lufs: e.target.checked ? -14.0 : null,
                            },
                          }), false)
                        }
                      />
                      <span>Audio Mastering (-14 LUFS)</span>
                    </label>
                  </div>

                  <div className="editor-field-box">
                    <div className="audio-box-header">
                      <span className="editor-label audio-heading">
                        <Music size={14} /> Audio, BGM &amp; SFX
                      </span>
                      <span className="muted text-xs">Auto-ducking turunkan BGM saat bicara</span>
                    </div>

                    <div className="audio-bgm-row">
                      <select
                        aria-label="Pilih musik latar (BGM)"
                        value={plan.audio.bgm_track ?? ''}
                        onChange={(e) => {
                          stopBgmPreview()
                          const nextTrack = e.target.value || null
                          mutatePlan((prev) => ({
                            ...prev,
                            audio: { ...prev.audio, bgm_track: nextTrack },
                          }), false)
                        }}
                      >
                        <option value="">Tanpa BGM</option>
                        {bgmTracks.map((track) => (
                          <option key={track.id} value={track.id}>
                            {track.label}{track.builtin ? ' (Bawaan)' : ' (Custom)'}
                          </option>
                        ))}
                      </select>

                      <button
                        type="button"
                        className={`audio-icon-btn${previewingBgm ? ' active' : ''}`}
                        disabled={!plan.audio.bgm_track}
                        onClick={() => toggleBgmPreview(plan.audio.bgm_track)}
                        title={previewingBgm ? 'Hentikan preview BGM' : 'Dengar preview BGM'}
                        aria-label={previewingBgm ? 'Hentikan preview BGM' : 'Dengar preview BGM'}
                      >
                        {previewingBgm ? <Square size={14} /> : <Play size={14} />}
                      </button>

                      <input
                        ref={bgmInputRef}
                        type="file"
                        accept=".mp3,.wav,.m4a,.ogg,.flac,audio/*"
                        className="sr-only"
                        onChange={(e) => void handleBgmUpload(e)}
                      />
                      <button
                        type="button"
                        className="audio-upload-btn"
                        disabled={uploadingBgm}
                        onClick={() => bgmInputRef.current?.click()}
                        title="Unggah file BGM sendiri (MP3/WAV/M4A, maks 20 MB)"
                      >
                        {uploadingBgm ? <LoaderCircle size={14} className="spinner" /> : <Upload size={14} />}
                        <span>Upload</span>
                      </button>
                    </div>

                    <div className="editor-toggle-grid">
                      <label className="editor-checkbox">
                        <input
                          type="checkbox"
                          checked={plan.audio.bgm_ducking}
                          disabled={!plan.audio.bgm_track}
                          onChange={(e) =>
                            mutatePlan((prev) => ({
                              ...prev,
                              audio: { ...prev.audio, bgm_ducking: e.target.checked },
                            }), false)
                          }
                        />
                        <span>Auto-Ducking BGM</span>
                      </label>
                      <label className="editor-checkbox">
                        <input
                          type="checkbox"
                          checked={plan.audio.sfx_enabled}
                          onChange={(e) =>
                            mutatePlan((prev) => ({
                              ...prev,
                              audio: { ...prev.audio, sfx_enabled: e.target.checked },
                            }), false)
                          }
                        />
                        <span>
                          Auto SFX{plan.audio.sfx_cues.length > 0 ? ` (${plan.audio.sfx_cues.length} cue)` : ' (hook & transisi)'}
                        </span>
                      </label>
                    </div>

                    <div className="audio-slider-grid">
                      <label className="audio-slider-row">
                        <span className="audio-slider-header">
                          <span className="audio-slider-label"><Volume2 size={13} /> Voice</span>
                          <span className="audio-slider-value">{Math.round((plan.audio.voice_volume ?? 1) * 100)}%</span>
                        </span>
                        <input
                          type="range"
                          className="audio-range"
                          min={0}
                          max={150}
                          step={5}
                          value={Math.round((plan.audio.voice_volume ?? 1) * 100)}
                          onChange={(e) =>
                            mutatePlan((prev) => ({
                              ...prev,
                              audio: { ...prev.audio, voice_volume: Number(e.target.value) / 100 },
                            }), false)
                          }
                        />
                      </label>

                      <label className="audio-slider-row">
                        <span className="audio-slider-header">
                          <span className="audio-slider-label">BGM</span>
                          <span className="audio-slider-value">{Math.round((plan.audio.bgm_volume ?? 0.12) * 100)}%</span>
                        </span>
                        <input
                          type="range"
                          className="audio-range"
                          min={0}
                          max={50}
                          step={1}
                          disabled={!plan.audio.bgm_track}
                          value={Math.round((plan.audio.bgm_volume ?? 0.12) * 100)}
                          onChange={(e) => {
                            const nextVol = Number(e.target.value) / 100
                            if (bgmAudioRef.current) {
                              bgmAudioRef.current.volume = Math.min(1, Math.max(0.1, nextVol * 3))
                            }
                            mutatePlan((prev) => ({
                              ...prev,
                              audio: { ...prev.audio, bgm_volume: nextVol },
                            }), false)
                          }}
                        />
                      </label>

                      <label className="audio-slider-row">
                        <span className="audio-slider-header">
                          <span className="audio-slider-label">SFX</span>
                          <span className="audio-slider-value">{Math.round((plan.audio.sfx_volume ?? 0.35) * 100)}%</span>
                        </span>
                        <input
                          type="range"
                          className="audio-range"
                          min={0}
                          max={100}
                          step={5}
                          disabled={!plan.audio.sfx_enabled}
                          value={Math.round((plan.audio.sfx_volume ?? 0.35) * 100)}
                          onChange={(e) =>
                            mutatePlan((prev) => ({
                              ...prev,
                              audio: { ...prev.audio, sfx_volume: Number(e.target.value) / 100 },
                            }), false)
                          }
                        />
                      </label>
                    </div>
                  </div>

                  <div className="editor-field-box">
                    <span className="editor-label">Watermark &amp; Kredit di Video</span>
                    <div className="editor-inline-row">
                      <input
                        type="text"
                        placeholder="@poinnyaginii"
                        value={branding.watermark_text ?? ''}
                        aria-label="Teks watermark brand"
                        onChange={(e) =>
                          mutatePlan((prev) => ({
                            ...prev,
                            branding: {
                              watermark_text: e.target.value || null,
                              watermark_position: prev.branding?.watermark_position ?? 'top_center',
                              source_credit_text: prev.branding?.source_credit_text ?? null,
                            },
                          }))
                        }
                      />
                      <select
                        aria-label="Posisi watermark"
                        value={branding.watermark_position}
                        onChange={(e) =>
                          mutatePlan((prev) => ({
                            ...prev,
                            branding: {
                              watermark_text: prev.branding?.watermark_text ?? null,
                              watermark_position: e.target.value as WatermarkPosition,
                              source_credit_text: prev.branding?.source_credit_text ?? null,
                            },
                          }))
                        }
                      >
                        <option value="top_center">Rapi (Atas-Tengah)</option>
                        <option value="anti_theft">Anti-Maling (Tengah)</option>
                      </select>
                    </div>
                    <input
                      type="text"
                      placeholder="Cr: YT / Nama Channel"
                      value={branding.source_credit_text ?? ''}
                      aria-label="Teks kredit sumber di layar"
                      onChange={(e) =>
                        mutatePlan((prev) => ({
                          ...prev,
                          branding: {
                            watermark_text: prev.branding?.watermark_text ?? null,
                            watermark_position: prev.branding?.watermark_position ?? 'top_center',
                            source_credit_text: e.target.value || null,
                          },
                        }))
                      }
                    />
                  </div>
                </div>
              ) : activeTab === 'thumbnail' ? (
                <div className="editor-tab-panel">
                  <div className="editor-field-box">
                    <span className="editor-label">Cover Studio 9:16 (1080×1920)</span>
                    <p className="muted text-xs">
                      Geser timeline video di sebelah kiri untuk memilih frame ekspresi terbaik, lalu atur teks &amp; gaya cover untuk TikTok, Reels, atau YouTube Shorts.
                    </p>
                  </div>

                  <div className="editor-field">
                    <span className="editor-label">Template cover</span>
                    <div className="preset-grid">
                      {COVER_TEMPLATES.map((tpl) => (
                        <button
                          key={tpl.id}
                          type="button"
                          className={`preset-card${coverTemplate === tpl.id ? ' active' : ''}`}
                          onClick={() => setCoverTemplate(tpl.id)}
                        >
                          <strong>{tpl.label}</strong>
                          <span>{tpl.desc}</span>
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="editor-field">
                    <label htmlFor="cover-headline">Headline cover (maks 3 baris)</label>
                    <input
                      id="cover-headline"
                      type="text"
                      maxLength={85}
                      value={coverHeadline}
                      placeholder="Teks punchy biar orang klik..."
                      onChange={(e) => setCoverHeadline(e.target.value)}
                    />
                  </div>

                  <div className="editor-field">
                    <label htmlFor="cover-kicker">Label kecil / kicker (opsional)</label>
                    <input
                      id="cover-kicker"
                      type="text"
                      maxLength={24}
                      value={coverKicker}
                      placeholder="Contoh: INSIGHT, QUOTE, STORY"
                      onChange={(e) => setCoverKicker(e.target.value)}
                    />
                  </div>

                  <div className="editor-field">
                    <span className="editor-label">Warna aksen</span>
                    <div className="cover-accent-row">
                      {COVER_ACCENTS.map((accent) => (
                        <button
                          key={accent.id}
                          type="button"
                          className={`cover-accent-swatch${coverAccent === accent.id ? ' active' : ''}`}
                          onClick={() => setCoverAccent(accent.id)}
                        >
                          <span className="swatch-dot" style={{ backgroundColor: accent.color }} />
                          <span>{accent.label}</span>
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="editor-toggle-grid">
                    <label className="editor-checkbox">
                      <input
                        type="checkbox"
                        checked={coverShowWatermark}
                        disabled={!branding.watermark_text?.trim()}
                        onChange={(e) => setCoverShowWatermark(e.target.checked)}
                      />
                      <span>
                        Watermark{branding.watermark_text?.trim() ? ` (${branding.watermark_text.trim()})` : ' (belum diisi)'}
                      </span>
                    </label>
                    <label className="editor-checkbox">
                      <input
                        type="checkbox"
                        checked={showGridGuide}
                        onChange={(e) => setShowGridGuide(e.target.checked)}
                      />
                      <span><Grid size={13} style={{ display: 'inline', verticalAlign: '-2px' }} /> Panduan crop profil 3:4</span>
                    </label>
                  </div>

                  <div className="cover-actions-row">
                    <button
                      type="button"
                      className="primary-button"
                      disabled={!!busy}
                      onClick={() => void saveCustomCover()}
                    >
                      {busy === 'thumb' ? <LoaderCircle size={15} className="spinner" /> : <Save size={15} />}
                      Simpan Cover ke Klip
                    </button>
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={!!busy}
                      onClick={() => void downloadCustomCover()}
                    >
                      <Download size={15} /> Unduh Cover JPG
                    </button>
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={!!busy}
                      onClick={() => void regenerateAutoCover()}
                      title="Generate ulang cover otomatis dengan deteksi wajah & ketajaman terbaik dari server"
                    >
                      <Sparkles size={15} /> Auto Terbaik
                    </button>
                  </div>
                </div>
              ) : (
                <div className="editor-tab-panel">
                  <div className="editor-field-box">
                    <div className="trim-header">
                      <span className="editor-label">Trim Klip (detik video sumber)</span>
                      <span className="trim-duration">Durasi {clipDuration.toFixed(1)}d</span>
                    </div>
                    <div className="trim-grid">
                      <div className="trim-control">
                        <label htmlFor="trim-start">Mulai ({formatSecondsPrecise(plan.source_start)})</label>
                        <div className="trim-input-row">
                          <button type="button" className="nudge-btn" onClick={() => nudgeTrim('source_start', -1)}>-1d</button>
                          <input
                            id="trim-start"
                            type="number"
                            step={0.5}
                            min={0}
                            value={Number(plan.source_start.toFixed(2))}
                            onChange={(e) =>
                              mutatePlan((prev) => ({ ...prev, source_start: Math.max(0, Number(e.target.value) || 0) }), false)
                            }
                          />
                          <button type="button" className="nudge-btn" onClick={() => nudgeTrim('source_start', 1)}>+1d</button>
                        </div>
                      </div>
                      <div className="trim-control">
                        <label htmlFor="trim-end">Akhir ({formatSecondsPrecise(plan.source_end)})</label>
                        <div className="trim-input-row">
                          <button type="button" className="nudge-btn" onClick={() => nudgeTrim('source_end', -1)}>-1d</button>
                          <input
                            id="trim-end"
                            type="number"
                            step={0.5}
                            min={0}
                            value={Number(plan.source_end.toFixed(2))}
                            onChange={(e) =>
                              mutatePlan((prev) => ({ ...prev, source_end: Math.max(0, Number(e.target.value) || 0) }), false)
                            }
                          />
                          <button type="button" className="nudge-btn" onClick={() => nudgeTrim('source_end', 1)}>+1d</button>
                        </div>
                      </div>
                    </div>
                  </div>

                  <div className="editor-field">
                    <div className="word-editor-header">
                      <span className="editor-label">Edit kata &amp; highlight subtitle</span>
                      <span className="muted text-xs">Klik warna untuk ganti: Normal · Highlight · Alert</span>
                    </div>
                    <div className="word-list">
                      {plan.captions.words.map((word, index) => (
                        <div key={`${word.start}-${index}`} className={`word-row emp-${word.emphasis}`}>
                          <button
                            type="button"
                            className="word-time"
                            title="Lompat ke detik ini di preview"
                            onClick={() => seekTo(word.start)}
                          >
                            {formatSecondsPrecise(word.start)}
                          </button>
                          <input
                            type="text"
                            className="word-input"
                            value={word.word}
                            aria-label={`Kata ke-${index + 1}`}
                            onChange={(e) => {
                              const nextVal = e.target.value
                              mutatePlan((prev) => {
                                const nextWords = [...prev.captions.words]
                                nextWords[index] = { ...nextWords[index], word: nextVal }
                                return { ...prev, captions: { ...prev.captions, words: nextWords } }
                              })
                            }}
                          />
                          <button
                            type="button"
                            className={`emphasis-pill emp-${word.emphasis}`}
                            title="Klik untuk ganti warna emphasis"
                            onClick={() =>
                              mutatePlan((prev) => {
                                const nextWords = [...prev.captions.words]
                                nextWords[index] = {
                                  ...nextWords[index],
                                  emphasis: cycleEmphasis(nextWords[index].emphasis),
                                }
                                return { ...prev, captions: { ...prev.captions, words: nextWords } }
                              })
                            }
                          >
                            {word.emphasis === 'alert' ? 'Alert' : word.emphasis === 'highlight' ? 'Highlight' : 'Normal'}
                          </button>
                          <button
                            type="button"
                            className="word-delete"
                            aria-label={`Hapus kata ${word.word}`}
                            title="Hapus kata ini"
                            onClick={() =>
                              mutatePlan((prev) => ({
                                ...prev,
                                captions: {
                                  ...prev.captions,
                                  words: prev.captions.words.filter((_, i) => i !== index),
                                },
                              }))
                            }
                          >
                            <Trash2 size={14} />
                          </button>
                        </div>
                      ))}
                      {plan.captions.words.length === 0 && (
                        <p className="muted text-sm">Belum ada kata subtitle pada klip ini.</p>
                      )}
                    </div>
                  </div>
                </div>
              )}
            </section>
          </div>

          <footer className="editor-footer">
            <div className="editor-status" role="status">
              {busy ? (
                <>
                  <LoaderCircle size={15} className="spinner" />
                  <span>{statusMessage}</span>
                </>
              ) : statusMessage ? (
                <>
                  <Check size={15} className="text-emerald-400" />
                  <span>{statusMessage}</span>
                </>
              ) : dirty ? (
                <span className="muted">Perubahan belum disimpan</span>
              ) : (
                <span className="muted">Siap di-export</span>
              )}
            </div>

            <div className="editor-footer-actions">
              <a
                className="secondary-button"
                href={clip.download_url}
                download={downloadFilename}
                title={downloadFilename}
              >
                <Download size={16} /> Unduh MP4
              </a>
              <button
                type="button"
                className="secondary-button"
                disabled={!!busy || !dirty}
                onClick={() => void savePlan()}
              >
                {busy === 'save' ? <LoaderCircle size={16} className="spinner" /> : <Save size={16} />}
                Simpan Plan
              </button>
              <button
                type="button"
                className="primary-button"
                disabled={!!busy}
                onClick={() => void exportMp4()}
              >
                {busy === 'export' ? <LoaderCircle size={16} className="spinner" /> : <Sparkles size={16} />}
                {busy === 'export' ? 'Merender MP4…' : 'Export Ulang MP4'}
              </button>
            </div>
          </footer>
        </>
      )}

      {!loading && !plan && (
        <div className="p-4 flex items-center gap-3">
          <Film size={18} className="muted" />
          <span className="muted">Data editor untuk klip ini tidak tersedia.</span>
        </div>
      )}
    </dialog>
  )
}
