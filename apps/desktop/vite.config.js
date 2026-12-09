import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  base: './',
  clearScreen: false,
  server: { port: 1420, strictPort: true },
  build: {
    // Two windows, two pages: the main window and the notch (a small always-on-top pill with its own bundle).
    rolldownOptions: {
      input: {
        main: 'index.html',
        notch: 'notch.html',
      },
    },
  },
});
