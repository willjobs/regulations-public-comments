import { existsSync, readFileSync, statSync } from 'node:fs'
import { defineConfig } from 'vitest/config'
import { svelte, vitePreprocess } from '@sveltejs/vite-plugin-svelte'
import { svelteTesting } from '@testing-library/svelte/vite'

import { readSnapshot, snapshotFilename } from './src/snapshot.ts'

export default defineConfig(() => {
  const file = new URL('./public/' + snapshotFilename, import.meta.url)
  const hasSnapshot = existsSync(file)
  if (hasSnapshot) {
    if (statSync(file).size > 5_000_000) throw new Error('Snapshot exceeds 5 MB.')
    readSnapshot(JSON.parse(readFileSync(file, 'utf8')))
  }
  return {
    define: { 'import.meta.env.EXPLORER_HAS_SNAPSHOT': hasSnapshot },
    base: './',
    plugins: [svelte({ preprocess: vitePreprocess() }), svelteTesting()],
    test: { environment: 'jsdom', include: ['tests/**/*.test.ts'] },
  }
})
