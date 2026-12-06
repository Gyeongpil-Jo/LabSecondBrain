import { fileURLToPath, URL } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

const DEV_PORT = 5173
const DEFAULT_API_PROXY_TARGET = 'http://127.0.0.1:8080'
const CHUNK_SIZE_WARNING_LIMIT_KB = 800

// changeOrigin stays off: the backend checks that Host matches Origin (05 2.4).
const apiProxyTarget = process.env.VITE_API_PROXY_TARGET ?? DEFAULT_API_PROXY_TARGET

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    port: DEV_PORT,
    strictPort: true,
    proxy: {
      '/api': { target: apiProxyTarget },
      '/ws': { target: apiProxyTarget, ws: true },
      '/mcp': { target: apiProxyTarget },
    },
  },
  build: {
    chunkSizeWarningLimit: CHUNK_SIZE_WARNING_LIMIT_KB,
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: false,
  },
})
