import type { CommentRecord } from './contracts'
import { encodeExport, exportBlob, parseImport, type ExportContext } from './files'

type FileJob = File | { records: CommentRecord[]; format: 'csv' | 'json'; context?: ExportContext }

self.onmessage = async ({ data }: MessageEvent<FileJob>) => {
  try {
    if (data instanceof File) {
      const dataset = parseImport(data.name, await data.text())
      self.postMessage({ dataset })
    } else {
      const blob = exportBlob(encodeExport(data.records, data.format, data.context), data.format)
      self.postMessage({ blob })
    }
  } catch (error) {
    self.postMessage({ error: error instanceof Error ? error.message : 'Unable to process this file.' })
  }
}
