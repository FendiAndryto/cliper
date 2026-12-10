import {
  ArrowUpDown,
  Check,
  CheckSquare,
  Clock,
  ExternalLink,
  Film,
  GitMerge,
  LoaderCircle,
  Play,
  RotateCcw,
  Save,
  SlidersHorizontal,
  Sparkles,
  Square,
  X,
} from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import type { DraftMoment, Project, RenderEngine } from './api'

const CATEGORY_LABELS: Record<string, string> = {
  comedy_rage: 'Lucu / Rage',
  education: 'Edukasi',
  debate_hottake: 'Debat / Opini',
  hype_climax: 'Hype / Klimaks',
  storytelling: 'Cerita',
  quotable: 'Quotable',
}

const LAYOUT_LABELS: Record<string, string> = {
  solo_face_track: 'Face Track',
  podcast_split: 'Split Screen',
  podcast_auto_switch: 'Auto Switch',
  gaming_webcam: 'Gaming Cam',
  blur_fill: 'Blur Fill',
}

function formatTimecode(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds))
  const hours = Math.floor(total / 3600)
  const mins = Math.floor((total % 3600) / 60)
  const secs = total % 60
  if (hours > 0) {
    return `${hours}:${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
  }
  return `${mins}:${String(secs).padStart(2, '0')}`
}

export function DraftBoard({
  project,
  defaultEngine,
  busy,
  discoveringMore,
  onRenderDrafts,
  onDiscoverMore,
  onMergeDrafts,
  onUpdateDraft,
  onOpenClip,
}: {
  project: Project
  defaultEngine: RenderEngine
  busy: boolean
  discoveringMore: boolean
  onRenderDrafts: (draftIds: string[], engine: RenderEngine) => Promise<void>
  onDiscoverMore: () => Promise<void>
  onMergeDrafts: (draftIds: string[]) => Promise<void>
  onUpdateDraft: (draftId: string, patch: { start_s?: number; end_s?: number; title?: string }) => Promise<void>
  onOpenClip: (clipId: string) => void
}) {
  const drafts = project.drafts ?? []
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [categoryFilter, setCategoryFilter] = useState<string>('all')
  const [sortBy, setSortBy] = useState<'score' | 'time'>('score')
  const [engineChoice, setEngineChoice] = useState<RenderEngine>(defaultEngine)
  const [draftError, setDraftError] = useState('')
  const [merging, setMerging] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editTitle, setEditTitle] = useState('')
  const [editStart, setEditStart] = useState(0)
  const [editEnd, setEditEnd] = useState(0)
  const [savingEdit, setSavingEdit] = useState(false)

  useEffect(() => {
    setEngineChoice(defaultEngine)
  }, [defaultEngine])

  useEffect(() => {
    setSelectedIds([])
    setCategoryFilter('all')
    setEditingId(null)
    setDraftError('')
  }, [project.id])

  // Drop stale selections if drafts refresh or finish rendering
  useEffect(() => {
    const validIds = new Set(drafts.map((d) => d.id))
    setSelectedIds((prev) => prev.filter((id) => validIds.has(id)))
  }, [drafts])

  const categories = useMemo(() => {
    const counts = new Map<string, number>()
    for (const draft of drafts) {
      if (draft.category) {
        counts.set(draft.category, (counts.get(draft.category) ?? 0) + 1)
      }
    }
    return [...counts.entries()].map(([id, count]) => ({
      id,
      label: CATEGORY_LABELS[id] ?? id,
      count,
    }))
  }, [drafts])

  const visibleDrafts = useMemo(() => {
    const filtered = categoryFilter === 'all'
      ? drafts
      : drafts.filter((item) => item.category === categoryFilter)
    return [...filtered].sort((a, b) => {
      if (sortBy === 'time') return a.start_s - b.start_s
      return b.score - a.score || a.start_s - b.start_s
    })
  }, [drafts, categoryFilter, sortBy])

  const unrenderedVisible = useMemo(
    () => visibleDrafts.filter((item) => !item.rendered),
    [visibleDrafts],
  )

  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds])

  function toggleDraft(id: string) {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]))
  }

  function toggleSelectAllUnrendered() {
    if (unrenderedVisible.length === 0) return
    const allSelected = unrenderedVisible.every((item) => selectedSet.has(item.id))
    if (allSelected) {
      const drop = new Set(unrenderedVisible.map((item) => item.id))
      setSelectedIds((prev) => prev.filter((id) => !drop.has(id)))
    } else {
      setSelectedIds((prev) => {
        const merged = new Set(prev)
        for (const item of unrenderedVisible) merged.add(item.id)
        return [...merged]
      })
    }
  }

  const selectedDrafts = useMemo(
    () => drafts.filter((item) => selectedSet.has(item.id)),
    [drafts, selectedSet],
  )
  const mergedSpanSec = useMemo(() => {
    if (selectedDrafts.length < 2) return 0
    const minS = Math.min(...selectedDrafts.map((d) => d.start_s))
    const maxE = Math.max(...selectedDrafts.map((d) => d.end_s))
    return Math.max(0, Math.round(maxE - minS))
  }, [selectedDrafts])

  function startEditDraft(draft: DraftMoment) {
    setDraftError('')
    setEditingId(draft.id)
    setEditTitle(draft.title)
    setEditStart(Math.round(draft.start_s))
    setEditEnd(Math.round(draft.end_s))
  }

  function nudgeEdit(field: 'start' | 'end', delta: number) {
    const maxDur = project.duration ?? 7200
    if (field === 'start') {
      setEditStart((prev) => Math.max(0, Math.min(editEnd - 5, prev + delta)))
    } else {
      setEditEnd((prev) => Math.min(Math.round(maxDur), Math.max(editStart + 5, prev + delta)))
    }
  }

  async function saveDraftEdit(draftId: string) {
    if (savingEdit || busy) return
    const span = editEnd - editStart
    if (span < 5) {
      setDraftError('Durasi draft minimal 5 detik.')
      return
    }
    if (span > 180) {
      setDraftError(`Durasi draft ${span}d melebihi batas maksimal 180 detik (3 menit).`)
      return
    }
    setSavingEdit(true)
    setDraftError('')
    try {
      await onUpdateDraft(draftId, {
        start_s: editStart,
        end_s: editEnd,
        title: editTitle.trim() || undefined,
      })
      setEditingId(null)
    } catch (failure) {
      setDraftError((failure as Error).message)
    } finally {
      setSavingEdit(false)
    }
  }

  async function handleMergeSelected() {
    if (selectedIds.length < 2 || merging || busy) return
    if (mergedSpanSec > 180) {
      setDraftError(
        `Jarak gabungan ${mergedSpanSec}d terlalu panjang (maks 180 detik). Pilih 2 draft yang lebih berdekatan atau urutkan berdasarkan "Urutan Video".`,
      )
      return
    }
    setMerging(true)
    setDraftError('')
    try {
      await onMergeDrafts([...selectedIds])
      setSelectedIds([])
    } catch (failure) {
      setDraftError((failure as Error).message)
    } finally {
      setMerging(false)
    }
  }

  async function handleBatchGenerate() {
    if (selectedIds.length === 0 || busy) return
    const toRender = [...selectedIds]
    setSelectedIds([])
    await onRenderDrafts(toRender, engineChoice)
  }

  async function handleSingleGenerate(draft: DraftMoment) {
    if (busy) return
    setSelectedIds((prev) => prev.filter((id) => id !== draft.id))
    await onRenderDrafts([draft.id], engineChoice)
  }

  const allUnrenderedSelected =
    unrenderedVisible.length > 0 && unrenderedVisible.every((item) => selectedSet.has(item.id))

  return (
    <div className="draft-board">
      <div className="draft-toolbar">
        <div className="draft-filters" role="group" aria-label="Filter kategori draft">
          <button
            type="button"
            className={`draft-filter-pill${categoryFilter === 'all' ? ' active' : ''}`}
            onClick={() => setCategoryFilter('all')}
          >
            Semua ({drafts.length})
          </button>
          {categories.map((cat) => (
            <button
              key={cat.id}
              type="button"
              className={`draft-filter-pill${categoryFilter === cat.id ? ' active' : ''}`}
              onClick={() => setCategoryFilter(cat.id)}
            >
              {cat.label} ({cat.count})
            </button>
          ))}
        </div>

        <div className="draft-toolbar-right">
          <button
            type="button"
            className="draft-sort-btn"
            onClick={() => setSortBy((prev) => (prev === 'score' ? 'time' : 'score'))}
            title="Ubah urutan daftar draft"
          >
            <ArrowUpDown size={14} aria-hidden="true" />
            {sortBy === 'score' ? 'Skor Tertinggi' : 'Urutan Video'}
          </button>
          <button
            type="button"
            className="secondary-button draft-discover-btn"
            disabled={busy || discoveringMore}
            onClick={() => void onDiscoverMore()}
          >
            {discoveringMore ? <LoaderCircle size={15} className="spinner" /> : <Sparkles size={15} />}
            {discoveringMore ? 'Mencari…' : 'Cari Momen Lainnya'}
          </button>
        </div>
      </div>

      <div className="draft-action-bar">
        <div className="draft-selection-controls">
          <button
            type="button"
            className="draft-select-all-btn"
            disabled={unrenderedVisible.length === 0 || busy}
            onClick={toggleSelectAllUnrendered}
          >
            {allUnrenderedSelected ? <CheckSquare size={15} /> : <Square size={15} />}
            <span>
              {allUnrenderedSelected
                ? 'Batal pilih semua'
                : `Pilih belum dirender (${unrenderedVisible.length})`}
            </span>
          </button>
          {selectedIds.length > 0 && (
            <span className="draft-selected-count">{selectedIds.length} dipilih</span>
          )}
          {selectedIds.length >= 2 && (
            <button
              type="button"
              className="secondary-button draft-merge-btn"
              disabled={busy || merging}
              onClick={() => void handleMergeSelected()}
              title={
                mergedSpanSec > 180
                  ? `Rentang gabungan ${mergedSpanSec}d melebihi maks 180 detik`
                  : `Gabungkan ${selectedIds.length} draft terpilih jadi 1 klip utuh (${mergedSpanSec}d)`
              }
            >
              {merging ? <LoaderCircle size={14} className="spinner" /> : <GitMerge size={14} />}
              <span>Gabung jadi 1 Klip ({mergedSpanSec}d)</span>
            </button>
          )}
        </div>

        <div className="draft-generate-controls">
          <label className="draft-engine-picker">
            <span className="sr-only">Engine render</span>
            <select
              aria-label="Engine render untuk draft terpilih"
              value={engineChoice}
              disabled={busy}
              onChange={(e) => setEngineChoice(e.target.value as RenderEngine)}
            >
              <option value="ffmpeg">FFmpeg Fast</option>
              <option value="remotion">Remotion Studio</option>
            </select>
          </label>
          <button
            type="button"
            className="primary-button draft-generate-btn"
            disabled={selectedIds.length === 0 || busy}
            onClick={() => void handleBatchGenerate()}
          >
            {busy ? <LoaderCircle size={16} className="spinner" /> : <Film size={16} />}
            {selectedIds.length > 0
              ? `Generate ${selectedIds.length} Klip Terpilih`
              : 'Pilih Draft untuk Generate'}
          </button>
        </div>
      </div>

      {draftError && (
        <p className="error text-sm" role="alert">{draftError}</p>
      )}

      {visibleDrafts.length === 0 ? (
        <div className="empty-results" role="status">
          <span className="empty-icon"><Sparkles size={24} aria-hidden="true" /></span>
          <p>
            {drafts.length === 0
              ? 'Draft momen hasil scan akan muncul di sini untuk kamu kurasi sebelum dirender.'
              : 'Tidak ada draft pada kategori ini.'}
          </p>
        </div>
      ) : (
        <div className="draft-list">
          {visibleDrafts.map((draft) => {
            const checked = selectedSet.has(draft.id)
            const categoryLabel = draft.category ? (CATEGORY_LABELS[draft.category] ?? draft.category) : null
            const layoutLabel = draft.recommended_layout
              ? (LAYOUT_LABELS[draft.recommended_layout] ?? draft.recommended_layout)
              : null
            const scoreMetrics = [
              { label: 'Hook', value: draft.viral_score?.hook },
              { label: 'Pacing', value: draft.viral_score?.pacing },
              { label: 'Value', value: draft.viral_score?.value_or_emotion },
            ].filter((m): m is { label: string; value: number } => typeof m.value === 'number')
            const durationSec = Math.max(1, Math.round(draft.duration_s || (draft.end_s - draft.start_s)))

            return (
              <article
                key={draft.id}
                className={`draft-card${checked ? ' selected' : ''}${draft.rendered ? ' rendered' : ''}`}
              >
                <div className="draft-card-top">
                  <label className="draft-check-label">
                    <input
                      type="checkbox"
                      checked={checked}
                      disabled={busy}
                      onChange={() => toggleDraft(draft.id)}
                      aria-label={`Pilih draft ${draft.title}`}
                    />
                    <span className="draft-score-badge">Skor {Math.round(draft.score)}</span>
                  </label>
                  <div className="draft-card-badges">
                    {categoryLabel && <span className="clip-badge category">{categoryLabel}</span>}
                    {layoutLabel && <span className="clip-badge">{layoutLabel}</span>}
                    {draft.rendered && (
                      <span className="draft-rendered-pill">
                        <Check size={12} aria-hidden="true" /> Sudah dirender
                      </span>
                    )}
                  </div>
                  <span className="draft-timecode">
                    {formatTimecode(draft.start_s)} – {formatTimecode(draft.end_s)} · {durationSec}d
                  </span>
                </div>

                <div className="draft-card-body">
                  <h3 className="draft-title">{draft.title}</h3>
                  {draft.hook_text && (
                    <p className="draft-hook">
                      <span className="draft-hook-tag">Hook</span>
                      <span>“{draft.hook_text}”</span>
                    </p>
                  )}

                  {(draft.summary || draft.snippet) && (
                    <div className="draft-preview-box">
                      {draft.summary && <p className="draft-summary">{draft.summary}</p>}
                      {draft.snippet && (
                        <p className="draft-snippet">“{draft.snippet}”</p>
                      )}
                    </div>
                  )}

                  {draft.reasoning && <p className="draft-reasoning">{draft.reasoning}</p>}

                  {editingId === draft.id && (
                    <div className="draft-range-editor">
                      <div className="draft-range-row">
                        <label className="draft-range-title-field">
                          <span>Judul draft</span>
                          <input
                            type="text"
                            maxLength={120}
                            value={editTitle}
                            onChange={(e) => setEditTitle(e.target.value)}
                          />
                        </label>
                      </div>
                      <div className="draft-range-controls">
                        <div className="draft-time-field">
                          <span>Mulai ({formatTimecode(editStart)})</span>
                          <div className="draft-nudge-group">
                            <button type="button" className="nudge-btn" onClick={() => nudgeEdit('start', -15)}>-15d</button>
                            <button type="button" className="nudge-btn" onClick={() => nudgeEdit('start', -5)}>-5d</button>
                            <input
                              type="number"
                              min={0}
                              step={1}
                              value={editStart}
                              aria-label="Detik mulai draft"
                              onChange={(e) => setEditStart(Math.max(0, Number(e.target.value) || 0))}
                            />
                            <button type="button" className="nudge-btn" onClick={() => nudgeEdit('start', 5)}>+5d</button>
                          </div>
                        </div>
                        <div className="draft-time-field">
                          <span>Akhir ({formatTimecode(editEnd)})</span>
                          <div className="draft-nudge-group">
                            <button type="button" className="nudge-btn" onClick={() => nudgeEdit('end', -10)}>-10d</button>
                            <input
                              type="number"
                              min={5}
                              step={1}
                              value={editEnd}
                              aria-label="Detik akhir draft"
                              onChange={(e) => setEditEnd(Math.max(0, Number(e.target.value) || 0))}
                            />
                            <button type="button" className="nudge-btn" onClick={() => nudgeEdit('end', 15)}>+15d</button>
                            <button type="button" className="nudge-btn" onClick={() => nudgeEdit('end', 30)}>+30d</button>
                          </div>
                        </div>
                      </div>
                      <div className="draft-range-footer">
                        <span className={`draft-span-badge${(editEnd - editStart) > 180 || (editEnd - editStart) < 5 ? ' warn' : ''}`}>
                          Durasi: {Math.max(0, editEnd - editStart)}d (maks 180d)
                        </span>
                        <div className="draft-range-btns">
                          <button
                            type="button"
                            className="secondary-button draft-inline-btn"
                            disabled={savingEdit}
                            onClick={() => setEditingId(null)}
                          >
                            <X size={13} /> Batal
                          </button>
                          <button
                            type="button"
                            className="primary-button draft-inline-btn"
                            disabled={savingEdit || busy}
                            onClick={() => void saveDraftEdit(draft.id)}
                          >
                            {savingEdit ? <LoaderCircle size={13} className="spinner" /> : <Save size={13} />}
                            Simpan Rentang
                          </button>
                        </div>
                      </div>
                    </div>
                  )}
                </div>

                <div className="draft-card-footer">
                  <div className="score-breakdown" aria-label="Rincian skor viral draft">
                    {scoreMetrics.map(({ label, value }) => (
                      <span key={label} className="score-chip">
                        {label} <strong>{Math.round(value)}</strong>
                      </span>
                    ))}
                  </div>

                  <div className="draft-card-actions">
                    <a
                      className="draft-watch-link"
                      href={draft.watch_url}
                      target="_blank"
                      rel="noreferrer"
                      title={`Buka sumber di menit ${formatTimecode(draft.start_s)}`}
                    >
                      <ExternalLink size={14} aria-hidden="true" /> Cek di YouTube
                    </a>

                    <button
                      type="button"
                      className={`draft-rerender-btn${editingId === draft.id ? ' active' : ''}`}
                      disabled={busy}
                      onClick={() => (editingId === draft.id ? setEditingId(null) : startEditDraft(draft))}
                      title="Perpanjang atau ubah rentang waktu & judul draft sebelum render"
                    >
                      <Clock size={13} /> Atur Waktu
                    </button>

                    {draft.rendered && draft.clip_id ? (
                      <>
                        <button
                          type="button"
                          className="secondary-button draft-inline-btn"
                          onClick={() => onOpenClip(draft.clip_id!)}
                        >
                          <SlidersHorizontal size={14} /> Buka &amp; Edit
                        </button>
                        <button
                          type="button"
                          className="draft-rerender-btn"
                          disabled={busy}
                          onClick={() => void handleSingleGenerate(draft)}
                          title={`Render ulang draft ini dengan ${engineChoice === 'remotion' ? 'Remotion Studio' : 'FFmpeg Fast'}`}
                        >
                          <RotateCcw size={13} /> Render Ulang
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        className="secondary-button draft-inline-btn primary-tint"
                        disabled={busy}
                        onClick={() => void handleSingleGenerate(draft)}
                      >
                        <Play size={14} /> Generate
                      </button>
                    )}
                  </div>
                </div>
              </article>
            )
          })}
        </div>
      )}
    </div>
  )
}
