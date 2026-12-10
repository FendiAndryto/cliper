import { LoaderCircle, Play, Square, Trash2, Upload, X } from 'lucide-react'
import { type ChangeEvent, type FormEvent, useEffect, useRef, useState } from 'react'
import { api, type AudioTrack, type PodcastLayoutPref, type RenderEngine, type RendererStatus, type Settings, type TranscriptionProvider, type WatermarkPosition } from './api'

export function SettingsDialog({ onClose }: { onClose: () => void }) {
  const [settings, setSettings] = useState<Settings | null>(null)
  const [rendererStatus, setRendererStatus] = useState<RendererStatus | null>(null)
  const [renderEngine, setRenderEngine] = useState<RenderEngine>('ffmpeg')
  const [bgmTracks, setBgmTracks] = useState<AudioTrack[]>([])
  const [defaultBgmTrack, setDefaultBgmTrack] = useState<string>('')
  const [defaultBgmVolume, setDefaultBgmVolume] = useState<number>(14)
  const [defaultBgmDucking, setDefaultBgmDucking] = useState<boolean>(true)
  const [defaultSfxEnabled, setDefaultSfxEnabled] = useState<boolean>(false)
  const [defaultSfxVolume, setDefaultSfxVolume] = useState<number>(32)
  const [uploadingBgm, setUploadingBgm] = useState(false)
  const [deletingBgm, setDeletingBgm] = useState(false)
  const [previewingBgm, setPreviewingBgm] = useState(false)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [loadAttempt, setLoadAttempt] = useState(0)

  const bgmAudioRef = useRef<HTMLAudioElement | null>(null)
  const bgmInputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    api.getSettings(controller.signal).then((loaded) => {
      if (controller.signal.aborted) return
      setSettings(loaded)
      setRenderEngine(loaded.render_engine ?? 'ffmpeg')
      setDefaultBgmTrack(loaded.default_bgm_track ?? '')
      setDefaultBgmVolume(Math.round((loaded.default_bgm_volume ?? 0.14) * 100))
      setDefaultBgmDucking(loaded.default_bgm_ducking ?? true)
      setDefaultSfxEnabled(loaded.default_sfx_enabled ?? false)
      setDefaultSfxVolume(Math.round((loaded.default_sfx_volume ?? 0.32) * 100))
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message)
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false)
    })
    api.getAudioLibrary(controller.signal)
      .then((library) => {
        if (!controller.signal.aborted) setBgmTracks(library.bgm)
      })
      .catch(() => { /* optional */ })
    api.getRenderers(controller.signal)
      .then((status) => {
        if (!controller.signal.aborted) setRendererStatus(status)
      })
      .catch(() => { /* optional */ })
    return () => {
      controller.abort()
      bgmAudioRef.current?.pause()
    }
  }, [loadAttempt])

  function stopBgmPreview() {
    if (bgmAudioRef.current) {
      bgmAudioRef.current.pause()
      bgmAudioRef.current.currentTime = 0
    }
    setPreviewingBgm(false)
  }

  function toggleBgmPreview() {
    if (!defaultBgmTrack) return
    const track = bgmTracks.find((item) => item.id === defaultBgmTrack)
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
    bgmAudioRef.current.volume = Math.min(1, Math.max(0.15, (defaultBgmVolume / 100) * 3))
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
      setDefaultBgmTrack(uploaded.id)
    } catch (failure) {
      setError((failure as Error).message)
    } finally {
      setUploadingBgm(false)
    }
  }

  async function handleDeleteBgm() {
    if (!defaultBgmTrack || deletingBgm) return
    const track = bgmTracks.find((item) => item.id === defaultBgmTrack)
    if (!track || track.builtin) return
    setDeletingBgm(true)
    setError('')
    try {
      stopBgmPreview()
      await api.deleteBgm(track.id)
      setBgmTracks((prev) => prev.filter((item) => item.id !== track.id))
      setDefaultBgmTrack('')
    } catch (failure) {
      setError((failure as Error).message)
    } finally {
      setDeletingBgm(false)
    }
  }

  const selectedTrack = bgmTracks.find((item) => item.id === defaultBgmTrack) ?? null

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (saving || !settings) return
    const form = new FormData(event.currentTarget)
    const geminiKey = String(form.get('gemini-key') ?? '').trim()
    const groqKey = String(form.get('groq-key') ?? '').trim()
    const brandWatermark = String(form.get('brand-watermark') ?? '').trim()
    const watermarkPosition = (form.get('watermark-position') as WatermarkPosition) || 'top_center'
    const showSourceCredit = form.has('show-source-credit')
    const defaultPodcastLayout = (form.get('podcast-layout') as PodcastLayoutPref) || 'auto'
    setSaving(true)
    setError('')
    try {
      await api.updateSettings({
        gemini_model: String(form.get('gemini-model')).trim(),
        transcription_provider: form.get('provider') as TranscriptionProvider,
        brand_watermark: brandWatermark || null,
        watermark_position: watermarkPosition,
        show_source_credit: showSourceCredit,
        default_podcast_layout: defaultPodcastLayout,
        default_bgm_track: defaultBgmTrack || null,
        default_bgm_volume: Number((defaultBgmVolume / 100).toFixed(2)),
        default_bgm_ducking: defaultBgmDucking,
        default_sfx_enabled: defaultSfxEnabled,
        default_sfx_volume: Number((defaultSfxVolume / 100).toFixed(2)),
        render_engine: renderEngine,
        ...(geminiKey || form.has('clear-gemini') ? { gemini_api_key: geminiKey } : {}),
        ...(groqKey || form.has('clear-groq') ? { groq_api_key: groqKey } : {}),
      })
      stopBgmPreview()
      onClose()
    } catch (failure) {
      setError((failure as Error).message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <dialog
      className="settings-dialog"
      ref={(dialog) => { if (dialog && !dialog.open) dialog.showModal() }}
      onClose={onClose}
      onCancel={(event) => { if (saving) event.preventDefault() }}
      aria-labelledby="settings-title"
    >
      <header className="panel-heading">
        <h2 id="settings-title">Pengaturan</h2>
        <button type="button" className="icon-button" onClick={onClose} aria-label="Tutup pengaturan" disabled={saving}>
          <X size={19} />
        </button>
      </header>
      {loading && <p className="muted" role="status">Memuat pengaturan…</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {!loading && !settings && (
        <button type="button" className="secondary-button" onClick={() => {
          setError('')
          setLoading(true)
          setLoadAttempt((attempt) => attempt + 1)
        }}>Coba Lagi</button>
      )}
      {settings && (
        <form className="settings-form" onSubmit={save}>
          <fieldset disabled={saving}>
            <label htmlFor="gemini-key">API key Gemini</label>
            <input id="gemini-key" name="gemini-key" type="password" autoComplete="new-password"
              placeholder={settings.gemini_api_key_masked ?? 'Belum dikonfigurasi'} />
            {settings.gemini_configured && (
              <label className="checkbox"><input name="clear-gemini" type="checkbox" /> Hapus API key Gemini tersimpan</label>
            )}
            <label htmlFor="gemini-model">Model Gemini</label>
            <input id="gemini-model" name="gemini-model" defaultValue={settings.gemini_model} required />
            <label htmlFor="provider">Penyedia transkripsi subtitle</label>
            <select id="provider" name="provider" defaultValue={settings.transcription_provider} aria-describedby="provider-hint">
              <option value="local_whisper">Whisper lokal</option>
              <option value="groq">Groq</option>
            </select>
            <p id="provider-hint" className="muted text-sm">Whisper lokal otomatis disempurnakan dengan Gemini. Pilih Groq (Whisper Large-v3, ada free tier) untuk akurasi &amp; kecepatan maksimal.</p>
            <label htmlFor="groq-key">API key Groq <span className="muted">(opsional)</span></label>
            <input id="groq-key" name="groq-key" type="password" autoComplete="new-password"
              placeholder={settings.groq_api_key_masked ?? 'Belum dikonfigurasi'} />
            {settings.groq_configured && (
              <label className="checkbox"><input name="clear-groq" type="checkbox" /> Hapus API key Groq tersimpan</label>
            )}
            <div className="settings-divider" role="separator" />
            <h3 className="settings-section-title">Branding &amp; Kredit Video</h3>
            <label htmlFor="brand-watermark">Watermark brand <span className="muted">(opsional)</span></label>
            <input id="brand-watermark" name="brand-watermark" type="text" maxLength={40}
              defaultValue={settings.brand_watermark ?? ''} placeholder="Contoh: @poinnyaginii"
              aria-describedby="watermark-hint" />
            <p id="watermark-hint" className="muted text-sm">Teks putih transparan dengan shadow tipis. Kosongkan jika tidak ingin menampilkan watermark.</p>
            <label htmlFor="watermark-position">Posisi watermark</label>
            <select id="watermark-position" name="watermark-position" defaultValue={settings.watermark_position}>
              <option value="top_center">Rapi — Atas-tengah (opacity 40%, muncul setelah hook)</option>
              <option value="anti_theft">Anti-maling — Area tengah / atas subtitle (opacity 27%)</option>
            </select>
            <label className="checkbox">
              <input name="show-source-credit" type="checkbox" defaultChecked={settings.show_source_credit} />
              <span>Tampilkan kredit sumber di layar video (<code>Cr: YT / NamaChannel</code>)</span>
            </label>
            <p className="muted text-sm">Kredit <code>Source / Full Video</code> &amp; judul episode di kotak Caption ditambahkan otomatis dari metadata YouTube.</p>

            <label htmlFor="podcast-layout">Mode kamera podcast (2–4 pembicara)</label>
            <select
              id="podcast-layout"
              name="podcast-layout"
              defaultValue={settings.default_podcast_layout ?? 'auto'}
              aria-describedby="podcast-layout-hint"
            >
              <option value="auto">Otomatis (AI pilih terbaik sesuai shot)</option>
              <option value="podcast_auto_switch">Auto Switch — Potong ke pembicara aktif + split saat crosstalk</option>
              <option value="podcast_split">Split Screen — Selalu atas-bawah 2 pembicara</option>
            </select>
            <p id="podcast-layout-hint" className="muted text-sm">
              Mode <strong>Auto Switch</strong> mendeteksi pergerakan bibir &amp; suara untuk cut kamera tegas ke pembicara aktif.
            </p>

            <div className="settings-divider" role="separator" />
            <h3 className="settings-section-title">Audio, BGM &amp; SFX Default</h3>
            <label htmlFor="default-bgm">Musik latar (BGM) default klip baru</label>
            <div className="audio-bgm-row">
              <select
                id="default-bgm"
                value={defaultBgmTrack}
                onChange={(e) => {
                  stopBgmPreview()
                  setDefaultBgmTrack(e.target.value)
                }}
              >
                <option value="">Tanpa BGM (fokus suara asli)</option>
                {bgmTracks.map((track) => (
                  <option key={track.id} value={track.id}>
                    {track.label}{track.builtin ? ' (Bawaan)' : ' (Custom)'}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className={`audio-icon-btn${previewingBgm ? ' active' : ''}`}
                disabled={!defaultBgmTrack}
                onClick={toggleBgmPreview}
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
                title="Unggah BGM custom (MP3/WAV/M4A, maks 20 MB)"
              >
                {uploadingBgm ? <LoaderCircle size={14} className="spinner" /> : <Upload size={14} />}
                <span>Upload</span>
              </button>
              {selectedTrack && !selectedTrack.builtin && (
                <button
                  type="button"
                  className="audio-icon-btn danger"
                  disabled={deletingBgm}
                  onClick={() => void handleDeleteBgm()}
                  title={`Hapus BGM "${selectedTrack.label}"`}
                  aria-label={`Hapus BGM ${selectedTrack.label}`}
                >
                  {deletingBgm ? <LoaderCircle size={14} className="spinner" /> : <Trash2 size={14} />}
                </button>
              )}
            </div>
            <div className="audio-slider-grid settings-audio-sliders">
              <label className="audio-slider-row">
                <span className="audio-slider-header">
                  <span className="audio-slider-label">Volume BGM default</span>
                  <span className="audio-slider-value">{defaultBgmVolume}%</span>
                </span>
                <input
                  type="range"
                  className="audio-range"
                  min={0}
                  max={50}
                  step={1}
                  disabled={!defaultBgmTrack}
                  value={defaultBgmVolume}
                  onChange={(e) => {
                    const nextVal = Number(e.target.value)
                    setDefaultBgmVolume(nextVal)
                    if (bgmAudioRef.current) {
                      bgmAudioRef.current.volume = Math.min(1, Math.max(0.1, (nextVal / 100) * 3))
                    }
                  }}
                />
              </label>
              <label className="audio-slider-row">
                <span className="audio-slider-header">
                  <span className="audio-slider-label">Volume SFX default</span>
                  <span className="audio-slider-value">{defaultSfxVolume}%</span>
                </span>
                <input
                  type="range"
                  className="audio-range"
                  min={0}
                  max={100}
                  step={5}
                  disabled={!defaultSfxEnabled}
                  value={defaultSfxVolume}
                  onChange={(e) => setDefaultSfxVolume(Number(e.target.value))}
                />
              </label>
            </div>
            <label className="checkbox">
              <input
                type="checkbox"
                checked={defaultBgmDucking}
                disabled={!defaultBgmTrack}
                onChange={(e) => setDefaultBgmDucking(e.target.checked)}
              />
              <span>Auto-Ducking BGM (volume musik turun otomatis saat pembicara berbicara)</span>
            </label>
            <label className="checkbox">
              <input
                type="checkbox"
                checked={defaultSfxEnabled}
                onChange={(e) => setDefaultSfxEnabled(e.target.checked)}
              />
              <span>Auto SFX ringan di hook awal &amp; transisi (<code>whoosh</code>, <code>pop</code>, <code>ding</code>)</span>
            </label>

            <div className="settings-divider" role="separator" />
            <h3 className="settings-section-title">Render Engine</h3>
            <label htmlFor="render-engine">Mesin render video &amp; motion graphics</label>
            <select
              id="render-engine"
              name="render-engine"
              value={renderEngine}
              onChange={(e) => setRenderEngine(e.target.value as RenderEngine)}
              aria-describedby="render-engine-hint"
            >
              <option value="ffmpeg">FFmpeg Fast [Default]</option>
              <option value="remotion">Remotion Studio (Motion Graphics &amp; Spring Physics)</option>
            </select>
            <p id="render-engine-hint" className="muted text-sm">
              {renderEngine === 'ffmpeg'
                ? 'Mode ringan & cepat (15–40s/klip, RAM <400 MB) memakai .ass kinetic subtitles dan hardware/x264 encoder.'
                : 'Merender hook spring-physics, lower-third broadcast card, dan kinetic typography via React/Remotion (lebih berat, disarankan untuk mesin spek tinggi/homeserver).'}
            </p>
            {renderEngine === 'remotion' && rendererStatus && (
              <div
                className={`renderer-status-note${rendererStatus.remotion.remotion_ready ? ' ready' : ' warn'}`}
                role="status"
              >
                {rendererStatus.remotion.remotion_ready ? (
                  <span>
                    Remotion Studio siap · Concurrency adaptif{' '}
                    <strong>{rendererStatus.remotion.resources.recommended_concurrency} worker</strong>{' '}
                    ({rendererStatus.remotion.resources.cpu_count} thread,{' '}
                    {rendererStatus.remotion.resources.total_ram_gb.toFixed(1)} GB RAM · cache{' '}
                    {rendererStatus.remotion.resources.offthread_cache_mb} MB)
                  </span>
                ) : (
                  <span>
                    {!rendererStatus.remotion.node_available
                      ? 'Node.js belum ditemukan di PATH. Pasang Node.js untuk memakai Remotion Studio.'
                      : 'Paket renderer-remotion belum terpasang. Jalankan npm install di folder renderer-remotion/.'}
                  </span>
                )}
              </div>
            )}
          </fieldset>
          <div className="flex flex-wrap justify-end gap-2">
            <button type="button" className="secondary-button" onClick={onClose} disabled={saving}>Batal</button>
            <button className="primary-button" disabled={saving}>
              {saving && <LoaderCircle size={17} className="spinner" />}
              {saving ? 'Menyimpan…' : 'Simpan' }
            </button>
          </div>
        </form>
      )}
    </dialog>
  )
}
