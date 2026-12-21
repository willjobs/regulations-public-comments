import js from '@eslint/js'
import prettier from 'eslint-config-prettier'
import svelte from 'eslint-plugin-svelte'
import globals from 'globals'
import ts from 'typescript-eslint'

export default ts.config(
  { ignores: ['dist/', 'public/runtime/', 'playwright-report/', 'test-results/'] },
  js.configs.recommended,
  ...ts.configs.recommended,
  ...svelte.configs['flat/recommended'],
  {
    files: ['**/*.svelte', '**/*.svelte.ts'],
    languageOptions: { parserOptions: { parser: ts.parser } },
  },
  { files: ['src/**/*.{ts,svelte}'], languageOptions: { globals: globals.browser } },
  { files: ['*.{ts,js}', 'scripts/*.mjs', 'tests/**/*.ts'], languageOptions: { globals: globals.node } },
  ...svelte.configs['flat/prettier'],
  prettier,
)
