import react from '@vitejs/plugin-react'
import federation from '@originjs/vite-plugin-federation'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [
    react(),
    federation({
      name: 'mfe_tickets',
      filename: 'remoteEntry.js',
      exposes: {
        './MyTickets': './src/MyTickets.jsx',
      },
      shared: ['react', 'react-dom'],
    }),
  ],
  build: {
    target: 'esnext',
  },
  server: {
    host: '0.0.0.0',
    port: 5002,
    strictPort: true,
    cors: true,
  },
  preview: {
    host: '0.0.0.0',
    port: 5002,
    strictPort: true,
    cors: true,
  },
})
