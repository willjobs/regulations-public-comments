import { defineConfig } from 'vitest/config'
import { svelte, vitePreprocess } from '@sveltejs/vite-plugin-svelte'
import { svelteTesting } from '@testing-library/svelte/vite'

export default defineConfig({
  base: './',
  plugins: [svelte({ preprocess: vitePreprocess() }), svelteTesting()],
  test: { environment: 'jsdom', include: ['tests/**/*.test.ts'] },
})
