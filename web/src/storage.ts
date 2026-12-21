import type { Passage } from './worker/inference'
import type { Collection } from './contracts'

export type RawRow = Record<string, unknown> & { commentId: string }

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
) {
  return transaction('readwrite', (meta, rows, embeddings) => {
    if (mode === 'replace') {
      rows.clear()
      embeddings.clear()
    }
    let superseded = false
    const previous = meta.get('active')
    previous.onsuccess = () => {
      // A superseded tab must not replace a newer collection checkpoint.
      const active = previous.result as Checkpoint | undefined
      if (
        mode !== 'replace' &&
        active?.request.id !== checkpoint.request.id &&
        !(mode === 'recover' && !active)
      ) {
        superseded = true
        return
      }
      meta.put(checkpoint, 'active')
      for (const row of records) rows.put(row, [checkpoint.request.id, row.commentId])
    }
    return () => {
      if (superseded) throw new Error('This collection no longer has the active saved checkpoint.')
    }
  })
}

export function loadCheckpoint() {
  return transaction('readonly', (meta, rows) => {
    const checkpoint = meta.get('active')
    const current = () => checkpoint.result as Checkpoint | undefined
    let records: IDBRequest<RawRow[]> | undefined
    checkpoint.onsuccess = () => {
      const id = current()?.request.id
      if (id) records = rows.getAll(IDBKeyRange.bound([id], [id, []]))
    }
    return () => {
      const saved = current()
      return saved && { ...saved, rows: records?.result ?? [] }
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
