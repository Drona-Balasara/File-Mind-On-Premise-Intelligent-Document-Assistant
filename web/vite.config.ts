import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The UI calls the Main Server on the same origin (/api), as it will behind Caddy, so the
// SameSite=strict refresh cookie works. In development Vite forwards /api to the server.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
})
