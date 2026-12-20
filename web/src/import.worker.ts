import { parseImport } from './files'

self.onmessage = async ({ data: file }: MessageEvent<File>) => {
  try {
    const dataset = parseImport(file.name, await file.text())
    self.postMessage({ dataset })
  } catch (error) {
    self.postMessage({ error: error instanceof Error ? error.message : 'Unable to read this file.' })
  }
}
