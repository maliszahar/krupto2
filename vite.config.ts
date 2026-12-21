import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import fs from 'node:fs';
import path from 'node:path';

const tokenPath = path.resolve('.local/session.token');
const sessionToken = fs.existsSync(tokenPath) ? fs.readFileSync(tokenPath, 'utf8').trim() : '';

export default defineConfig({
  plugins: [react()],
  server: {
    host: '0.0.0.0',
    allowedHosts: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8765',
        changeOrigin: false,
        configure: (proxy) => proxy.on('proxyReq', (request) => {
          if (sessionToken) request.setHeader('x-session-token', sessionToken);
          request.setHeader('origin', 'http://localhost:5173');
        }),
      },
    },
  },
});
