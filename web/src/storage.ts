import type { Passage } from './worker/inference'
import type { Collection, MirrorProgress } from './contracts'

export type RawRow = Record<string, unknown> & { commentId: string }
type StoredRow = { row: RawRow; order: number }

function isStoredRow(value: RawRow | StoredRow): value is StoredRow {
  return (
    typeof value.order === 'number' &&
    !!value.row &&
    typeof value.row === 'object' &&
    'commentId' in value.row &&
    !('commentId' in value)
  )
}

export interface CachedEmbeddings {
  passages: Passage[]
  buffer: ArrayBuffer
  skipped: number
}

export interface Checkpoint {
  request: Collection
  complete: boolean
  expected?: number
  issue?: string
  mirror?: MirrorProgress
}

function open() {
  return new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open('public-comment-explorer', 2)
    request.onupgradeneeded = ({ oldVersion }) => {
      if (oldVersion < 1) {
        request.result.createObjectStore('checkpoint')
        request.result.createObjectStore('records')
      }
      if (oldVersion < 2) request.result.createObjectStore('embeddings')
    }
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(new Error('Browser storage is unavailable.'))
    request.onblocked = () => reject(new Error('Browser storage is blocked by another tab.'))
  })
}

async function transaction<T>(
  mode: IDBTransactionMode,
  work: (meta: IDBObjectStore, rows: IDBObjectStore, embeddings: IDBObjectStore) => () => T,
) {
  const db = await open()
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction(['checkpoint', 'records', 'embeddings'], mode)
      const value = work(
        tx.objectStore('checkpoint'),
        tx.objectStore('records'),
        tx.objectStore('embeddings'),
      )
      tx.oncomplete = () => {
        try {
          resolve(value())
        } catch (error) {
          reject(error)
        }
      }
      tx.onabort = () => reject(new Error('Could not save local data. Storage may be full or disabled.'))
    })
  } finally {
    db.close()
  }
}

export function saveCheckpoint(
  checkpoint: Checkpoint,
  records: RawRow[],
  mode: 'replace' | 'recover' | 'update' = 'update',
  { replaceId, firstRowIndex = 0 }: { replaceId?: string; firstRowIndex?: number } = {},
) {
  return transaction('readwrite', (meta, rows, embeddings) => {
    let superseded = false
    const previous = meta.get('active')
    previous.onsuccess = () => {
      // A superseded tab must not replace a newer collection checkpoint.
      const active = previous.result as Checkpoint | undefined
      if (
        (replaceId !== undefined && active?.request.id !== replaceId) ||
        (mode !== 'replace' &&
          active?.request.id !== checkpoint.request.id &&
          !(mode === 'recover' && !active))
      ) {
        superseded = true
        return
      }
      if (mode === 'replace') {
        rows.clear()
        embeddings.clear()
      }
      meta.put(checkpoint, 'active')
      records.forEach((row, index) =>
        rows.put({ row, order: firstRowIndex + index } satisfies StoredRow, [
          checkpoint.request.id,
          row.commentId,
        ]),
      )
    }
    return () => {
      if (superseded) throw new Error('This collection no longer has the active saved checkpoint.')
    }
  })
}

export function loadCheckpoint(includeRows?: (request: Collection) => boolean) {
  return transaction('readonly', (meta, rows) => {
    const checkpoint = meta.get('active')
    const current = () => checkpoint.result as Checkpoint | undefined
    let records: IDBRequest<(RawRow | StoredRow)[]> | undefined
    checkpoint.onsuccess = () => {
      const request = current()?.request
      if (request && (!includeRows || includeRows(request))) {
        const id = request.id
        records = rows.getAll(IDBKeyRange.bound([id], [id, []]))
      }
    }
    return () => {
      const saved = current()
      if (!saved) return
      const ordered = (records?.result ?? []).map((value, order) =>
        isStoredRow(value) ? value : { row: value, order },
      )
      ordered.sort((a, b) => a.order - b.order)
      return { ...saved, rows: ordered.map(({ row }) => row) }
    }
  })
}

export function clearCheckpoint() {
  return transaction('readwrite', (meta, rows, embeddings) => {
    meta.clear()
    rows.clear()
    embeddings.clear()
    return () => undefined
  })
}

export function readEmbeddings(id: string, cacheKey: string) {
  return transaction('readonly', (_meta, _rows, embeddings) => {
    const cached = embeddings.get([id, cacheKey])
    return () => cached.result as CachedEmbeddings | undefined
  })
}

export function saveEmbeddings(id: string, cacheKey: string, value: CachedEmbeddings) {
  return transaction('readwrite', (meta, _rows, embeddings) => {
    const checkpoint = meta.get('active')
    checkpoint.onsuccess = () => {
      if (checkpoint.result?.request.id === id) embeddings.put(value, [id, cacheKey])
    }
    return () => undefined
  })
}
