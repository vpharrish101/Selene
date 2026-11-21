import process from 'node:process'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const apiOrigin = process.env.SELENE_API_ORIGIN || 'http://localhost:8000'

export default defineConfig({
  plugins: [react()],
  resolve: {
    dedupe: ['react', 'react-dom'],
  },
  server: {
    port: 5000,
    host: '0.0.0.0',
    allowedHosts: true,
    proxy: {
      '/query': apiOrigin,
      '/ingest': apiOrigin,
      '/search': apiOrigin,
      '/graph': apiOrigin,
      '/debug': apiOrigin,
      '/stats': apiOrigin,
      '/reindex': apiOrigin,
      '/health': apiOrigin,
    },
  },
})
