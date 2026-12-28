import { existsSync, readFileSync, statSync } from 'node:fs'
import { defineConfig } from 'vitest/config'
import { svelte, vitePreprocess } from '@sveltejs/vite-plugin-svelte'
import { svelteTesting } from '@testing-library/svelte/vite'

import { readSnapshot, snapshotFilename } from './src/snapshot.ts'

const { dependencies } = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8'))

export default defineConfig(() => {
  const file = new URL('./public/' + snapshotFilename, import.meta.url)
  const hasSnapshot = existsSync(file)
  if (hasSnapshot) {
    if (statSync(file).size > 5_000_000) throw new Error('Snapshot exceeds 5 MB.')
    readSnapshot(JSON.parse(readFileSync(file, 'utf8')))
  }
  return {
    define: {
      'import.meta.env.EXPLORER_HAS_SNAPSHOT': hasSnapshot,
      'import.meta.env.EXPLORER_PYODIDE_VERSION': JSON.stringify(dependencies.pyodide),
    },
    base: './',
    // The About page is a second, static entry that shares the fonts and styles.
    build: { rolldownOptions: { input: ['index.html', 'about/index.html'] } },
    plugins: [svelte({ preprocess: vitePreprocess() }), svelteTesting()],
    test: { environment: 'jsdom', include: ['tests/**/*.test.ts'] },
  }
})
