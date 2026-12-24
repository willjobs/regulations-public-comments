import { protocolVersion, type Action, type Command, type Reply } from './protocol'

export class WorkerClient {
  private readonly worker = new Worker(new URL('./runtime.worker.ts', import.meta.url), {
    type: 'module',
  })
  private revision = 0
  private closed = false
  private readonly pending = new Map<
    string,
    {
      resolve: (value: unknown) => void
      reject: (reason: Error) => void
      progress?: (stage: string) => void
      revision: number
    }
  >()

  constructor(private readonly dataset: string) {
    this.worker.onmessage = ({ data }: MessageEvent<Reply>) => {
      const job = this.pending.get(data.job)
      if (
        !job ||
        data.version !== protocolVersion ||
        data.dataset !== dataset ||
        data.revision !== job.revision
      )
        return
      if ('progress' in data) {
        job.progress?.(data.progress)
        return
      }
      if ('error' in data && data.fatal) {
        this.close(data.error)
        return
      }
      this.pending.delete(data.job)
      if ('error' in data) job.reject(new Error(data.error))
      else job.resolve(data.result)
    }
    this.worker.onerror = () => this.close('The background worker stopped unexpectedly.')
    this.worker.onmessageerror = () => this.close('Could not read the worker response.')
  }

  run<T>(action: Action, payload: unknown, progress?: (stage: string) => void): Promise<T> {
    if (this.closed) return Promise.reject(new Error('The background worker has stopped.'))
    const job = crypto.randomUUID()
    const revision = ++this.revision
    const command: Command = {
      version: protocolVersion,
      dataset: this.dataset,
      revision,
      job,
      action,
      payload,
      runtime: new URL(
        `runtime/${import.meta.env.EXPLORER_PYODIDE_VERSION}/`,
        new URL(import.meta.env.BASE_URL, document.baseURI),
      ).href,
    }
    return new Promise((resolve, reject) => {
      this.pending.set(job, { resolve: (result) => resolve(result as T), reject, progress, revision })
      try {
        this.worker.postMessage(command)
      } catch (error) {
        this.pending.delete(job)
        reject(error)
      }
    })
  }

  get isClosed() {
    return this.closed
  }

  close(message = 'Background work stopped.') {
    this.closed = true
    this.worker.terminate()
    for (const job of this.pending.values()) job.reject(new Error(message))
    this.pending.clear()
  }
}
