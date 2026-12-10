import { Check, CircleAlert, Clock, FolderOpen, LoaderCircle, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import type { ProjectSummary, Status } from './api'

const statusLabels: Record<Status, string> = {
  queued: 'Antrean',
  running: 'Proses',
  ready: 'Selesai',
  failed: 'Gagal',
}

function fallbackProjectLabel(url: string) {
  try {
    const parsed = new URL(url)
    const videoId = parsed.searchParams.get('v')
    if (videoId) return `YouTube · ${videoId}`
    return parsed.pathname.replace(/^\//, '') || url
  } catch {
    return url
  }
}

export function ProjectHistory({
  projects,
  activeId,
  loading,
  deletingId,
  onSelect,
  onNewProject,
  onDelete,
}: {
  projects: ProjectSummary[]
  activeId: string | null
  loading: boolean
  deletingId: string | null
  onSelect: (id: string) => void
  onNewProject: () => void
  onDelete: (id: string) => void
}) {
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null)

  return (
    <section className="panel history-panel" aria-labelledby="history-title">
      <header className="panel-heading">
        <div className="history-heading-group">
          <h2 id="history-title">Riwayat proyek</h2>
          {projects.length > 0 && <span className="muted text-sm">{projects.length}</span>}
        </div>
        <button type="button" className="history-new-button" onClick={onNewProject} title="Buat proyek baru">
          <Plus size={15} aria-hidden="true" /> Baru
        </button>
      </header>

      {loading && projects.length === 0 ? (
        <p className="muted mt-3 text-sm" role="status">Memuat riwayat…</p>
      ) : projects.length === 0 ? (
        <div className="history-empty">
          <FolderOpen size={20} aria-hidden="true" />
          <p>Proyek yang kamu buat akan tersimpan di sini.</p>
        </div>
      ) : (
        <ul className="history-list">
          {projects.map((item) => {
            const active = item.id === activeId
            const busy = item.status === 'running'
            const deleting = deletingId === item.id
            const confirming = confirmDeleteId === item.id
            const label = item.source_title?.trim() || fallbackProjectLabel(item.url)
            const subtitle = item.channel_name?.trim() || item.channel_handle?.trim() || null

            return (
              <li key={item.id} className={`history-item${active ? ' active' : ''}`}>
                <button
                  type="button"
                  className="history-select"
                  aria-current={active ? 'page' : undefined}
                  onClick={() => {
                    setConfirmDeleteId(null)
                    onSelect(item.id)
                  }}
                >
                  <span className="history-select-row">
                    {item.thumbnail ? (
                      <img
                        className="history-thumb"
                        src={item.thumbnail}
                        alt=""
                        loading="lazy"
                        decoding="async"
                      />
                    ) : (
                      <span className="history-thumb placeholder" aria-hidden="true">
                        <FolderOpen size={15} />
                      </span>
                    )}
                    <span className="history-select-text">
                      <span className="history-item-title">{label}</span>
                      {subtitle && <span className="history-item-channel">{subtitle}</span>}
                      <span className="history-item-meta">
                        <span className={`status-pill ${item.status}`}>
                          {item.status === 'ready' && <Check size={11} aria-hidden="true" />}
                          {item.status === 'running' && <LoaderCircle size={11} className="spinner" aria-hidden="true" />}
                          {item.status === 'queued' && <Clock size={11} aria-hidden="true" />}
                          {item.status === 'failed' && <CircleAlert size={11} aria-hidden="true" />}
                          {statusLabels[item.status]}
                        </span>
                        <span className="muted">
                          {(item.draft_count ?? 0) > 0
                            ? `${item.draft_count} draft · ${item.clip_count} klip`
                            : `${item.clip_count} klip`}
                        </span>
                      </span>
                    </span>
                  </span>
                </button>
                <div className="history-actions">
                  {confirming ? (
                    <button
                      type="button"
                      className="history-confirm-delete"
                      disabled={deleting || busy}
                      aria-label={`Konfirmasi hapus ${label}`}
                      onClick={() => {
                        setConfirmDeleteId(null)
                        onDelete(item.id)
                      }}
                    >
                      {deleting ? '…' : 'Hapus?'}
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="history-delete-button"
                      disabled={deleting || busy}
                      title={busy ? 'Sedang diproses' : 'Hapus proyek'}
                      aria-label={`Hapus proyek ${label}`}
                      onClick={() => setConfirmDeleteId(item.id)}
                    >
                      <Trash2 size={15} aria-hidden="true" />
                    </button>
                  )}
                </div>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
