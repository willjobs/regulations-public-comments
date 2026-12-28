/// <reference lib="webworker" />
import type { PyodideInterface } from 'pyodide'
import { UMAP } from 'umap-js'
import { readEmbeddings, saveEmbeddings } from '../storage'
import bridge from './bridge.py?raw'
import { loadInference, type Passage } from './inference'
import { protocolVersion, type Command, type Reply } from './protocol'

const scope = self as unknown as DedicatedWorkerGlobalScope
let boot: Promise<PyodideInterface> | undefined
let acquisitionQueue: Promise<unknown> = Promise.resolve()
let inference: ReturnType<typeof loadInference> | undefined
const pause = () => new Promise<void>((resolve) => setTimeout(resolve, 0))

function getInference(runtime: string) {
  return (inference ??= loadInference(runtime).catch((error: unknown) => {
    inference = undefined
    throw error
  }))
}

async function start(runtime: string) {
  const manifestResponse = await fetch(runtime + 'manifest.json')
  if (!manifestResponse.ok)
    throw new Error('The Python runtime assets are unavailable. Try again or rebuild the site.')
  const manifest: { packages: string[]; wheel: string } = await manifestResponse.json()
  const script = runtime + 'pyodide.mjs'
  const { loadPyodide }: typeof import('pyodide') = await import(/* @vite-ignore */ script)
  const py = await loadPyodide({ indexURL: runtime })
  await py.loadPackage(manifest.packages.filter((name) => !['numpy', 'scikit-learn'].includes(name)))
  py.globals.set('wheel_url', runtime + manifest.wheel)
  await py.runPythonAsync('import micropip\nawait micropip.install(wheel_url, deps=False)')
  py.globals.set('browser_fetch', async (url: string, key: string) => {
    const target = new URL(url)
    if (target.origin !== 'https://api.regulations.gov' || target.username || target.password)
      throw new Error('Invalid Regulations.gov request destination.')
    const response = await fetch(target, {
      headers: { 'X-Api-Key': key },
      credentials: 'omit',
      redirect: 'error',
      cache: 'no-store',
      signal: AbortSignal.timeout(60_000),
    })
    return JSON.stringify({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: await response.text(),
    })
  })
  py.runPython(bridge)
  return py
}

function python<T>(py: PyodideInterface, action: string, payload: unknown, buffer?: Uint8Array): T {
  const dispatch = py.globals.get('dispatch')
  try {
    const reply = JSON.parse(dispatch(action, JSON.stringify(payload ?? null), buffer))
    if (reply.error) throw new Error(reply.error)
    return reply.result as T
  } finally {
    dispatch.destroy()
  }
}

async function acquisition(py: PyodideInterface, action: string, payload: unknown) {
  if (!('Suspending' in WebAssembly && 'promising' in WebAssembly))
    throw new Error(
      'Live collection requires a browser with WebAssembly Promise Integration. You can still import files.',
    )
  const dispatch = py.globals.get('dispatch')
  try {
    const response = JSON.parse(await dispatch.callPromising(action, JSON.stringify(payload), null))
    if (response.error) throw new Error(response.error)
    return response.result
  } finally {
    dispatch.destroy()
  }
}

async function semantic(
  py: PyodideInterface,
  runtime: string,
  checkpoint: string | null,
  progress: (message: string) => void,
) {
  const variants = python<[string, string][]>(py, 'variants', null)
  if (!variants.length) return null
  // Phase 1 variant IDs are content fingerprints of exact source text.
  const digest =
    checkpoint &&
    (await crypto.subtle.digest(
      'SHA-256',
      new TextEncoder().encode(JSON.stringify(variants.map(([id]) => id))),
    ))
  const key = digest
    ? 'minilm-751bff371-q8-window256-overlap32-span2-f32:' +
      Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, '0')).join('')
    : undefined
  if (checkpoint && key) {
    const cached = await readEmbeddings(checkpoint, key).catch(() => undefined)
    if (cached) {
      try {
        progress('Restoring local embeddings')
        return {
          manifest: python(py, 'embed', cached.passages, new Uint8Array(cached.buffer)),
          skipped: cached.skipped,
        }
      } catch {
        // Use fresh inference if a cached buffer fails validation.
      }
    }
  }
  progress('Loading the local language model')
  const model = await getInference(runtime)
  const passages: Passage[] = []
  const vectors: Float32Array[] = []
  let skipped = 0
  for (const [index, [id, text]] of variants.entries()) {
    let windows
    try {
      windows = model.windows(text, true)
    } catch {
      skipped++
      continue
    }
    for (const chunk of windows) {
      if (passages.length >= 10_000)
        throw new Error('This collection exceeds the 10,000-passage model limit.')
      passages.push({ variant_id: id, start: chunk.start, end: chunk.end })
      vectors.push(await model.encode(chunk.ids))
    }
    if (index % 5 === 0) {
      progress(`Embedding distinct text · ${index + 1} of ${variants.length}`)
      await pause()
    }
  }
  if (!passages.length) return null
  const matrix = new Float32Array(vectors.length * 384)
  vectors.forEach((vector, index) => matrix.set(vector, index * 384))
  const manifest = python(py, 'embed', passages, new Uint8Array(matrix.buffer))
  if (checkpoint && key)
    await saveEmbeddings(checkpoint, key, { passages, buffer: matrix.buffer, skipped }).catch(() => {})
  return { manifest, skipped }
}

type RawTopics = {
  fitted_ids: string[]
  assignments: Record<string, string | null>
  topics: { id: string; keywords: string[]; name?: string }[]
  version: string
}

async function topics(py: PyodideInterface, progress: (message: string) => void) {
  progress('Finding topics')
  const topics = python<RawTopics>(py, 'topics', null)
  const ids = topics.fitted_ids
  if (ids.length >= 4 && ids.length <= 500) {
    progress('Projecting the topic map with UMAP')
    const project = py.runPython('session.projection_vectors()')
    try {
      const bytes: Uint8Array<ArrayBuffer> = project.toJs()
      const flat = new Float32Array(bytes.buffer, bytes.byteOffset, bytes.byteLength / 4)
      const rows = ids.map((_, i) => Array.from(flat.subarray(i * 384, (i + 1) * 384)))
      let seed = 42
      const reducer = new UMAP({
        nNeighbors: Math.min(15, ids.length - 1),
        random: () => (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 2 ** 32,
      })
      const positions = await reducer.fitAsync(rows)
      if (
        positions.length === ids.length &&
        positions.every((point) => point.length === 2 && point.every(Number.isFinite))
      ) {
        return {
          ...topics,
          projection: {
            method: 'umap',
            settings: { implementation: 'umap-js 1.4.0', neighbors: Math.min(15, ids.length - 1), seed: 42 },
            points: ids.map((record_id, index) => ({
              record_id,
              x: positions[index][0],
              y: positions[index][1],
            })),
          },
        }
      }
    } catch {
      // Python PCA is available for small/large collections and UMAP failures.
    } finally {
      project.destroy()
    }
  }
  return { ...topics, projection: python(py, 'pca', null) }
}

async function run(command: Command) {
  const { version, job, dataset, revision, action, payload, runtime } = command
  if (version !== protocolVersion) return
  const meta = { version, job, dataset, revision }
  const reply = (detail: { progress: string } | { result: unknown } | { error: string; fatal?: true }) =>
    scope.postMessage({ ...meta, ...detail } satisfies Reply)
  const progress = (stage: string) => reply({ progress: stage })
  try {
    if (!boot) {
      progress('Loading the Python worker')
      boot = start(runtime).catch((error: unknown) => {
        boot = undefined
        throw error
      })
    }
    const py = await boot
    let result
    if (action === 'semantic') {
      await py.loadPackage('numpy')
      result = await semantic(py, runtime, payload as string | null, progress)
    } else if (action === 'topics') {
      await py.loadPackage('scikit-learn')
      result = await topics(py, progress)
    } else if (action === 'query') {
      const query = payload as { query: string; smart: boolean }
      const vector = query.smart ? await (await getInference(runtime)).query(query.query) : undefined
      result = python(py, action, payload, vector && new Uint8Array(vector.buffer))
    } else if (
      [
        'resolve',
        'freshness',
        'validate',
        'collect',
        'listHeaders',
        'fetchDetails',
        'next',
        'closeCollection',
      ].includes(action)
    ) {
      const pending = acquisitionQueue.then(() => acquisition(py, action, payload))
      acquisitionQueue = pending.catch(() => undefined)
      result = await pending
    } else result = python(py, action, payload)
    reply({ result })
  } catch (error) {
    const message = error instanceof Error ? error.message : 'Background work failed.'
    if (/fatally failed|JavaScript frames found between WebAssembly\.Suspending/i.test(message)) {
      reply({ error: 'The browser runtime stopped. Retry to start a fresh worker.', fatal: true })
    } else reply({ error: message })
  }
}

scope.onmessage = ({ data }: MessageEvent<Command>) => void run(data)
