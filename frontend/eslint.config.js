import reactHooks from 'eslint-plugin-react-hooks'
import { defineConfig, globalIgnores } from 'eslint/config'
import tseslint from 'typescript-eslint'

// 06 1.3: only src/lib/mermaid.ts may import pele, and only src/api/ may use
// fetch and WebSocket (src/test/ holds the mocks of 10.1 and is exempt too).
const peleImportRule = [
  'error',
  {
    patterns: [
      {
        group: ['pele', 'pele/*'],
        message: 'Import pele only through src/lib/mermaid.ts (06 4).',
      },
    ],
  },
]

const networkGlobalsRule = [
  'error',
  { name: 'fetch', message: 'Only modules in src/api/ may call fetch (06 1.2).' },
  { name: 'WebSocket', message: 'Only modules in src/api/ may open a WebSocket (06 1.2).' },
]

export default defineConfig([
  globalIgnores(['dist', 'node_modules']),
  tseslint.configs.recommended,
  reactHooks.configs.flat.recommended,
  {
    files: ['src/**/*.{ts,tsx}'],
    ignores: ['src/lib/mermaid.ts'],
    rules: { 'no-restricted-imports': peleImportRule },
  },
  {
    files: ['src/**/*.{ts,tsx}'],
    ignores: ['src/api/**', 'src/test/**'],
    rules: { 'no-restricted-globals': networkGlobalsRule },
  },
])
