import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const server = process.env.SPANBOOK_URL ?? 'http://127.0.0.1:8321'

export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': server, '/v1': server } },
})
