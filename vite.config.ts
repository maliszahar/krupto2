import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { buildViteServerOptions } from './scripts/dev-config.mjs';

export default defineConfig({
  base: './',
  plugins: [react()],
  server: buildViteServerOptions(process.env),
});
