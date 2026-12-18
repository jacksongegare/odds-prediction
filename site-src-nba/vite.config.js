import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { viteSingleFile } from 'vite-plugin-singlefile';
import { fileURLToPath } from 'node:url';

// Files both maps use live in ../site-shared (imported as @shared/...). dedupe makes their react/gsap imports resolve to this folder's node_modules.
export default defineConfig({
  base: './',
  plugins: [react(), viteSingleFile()],
  resolve: {
    alias: {
      '@shared': fileURLToPath(new URL('../site-shared', import.meta.url)),
      // fonts.css in site-shared points at the font files in this folder's node_modules
      '@fontsource-variable': fileURLToPath(new URL('./node_modules/@fontsource-variable', import.meta.url))
    },
    dedupe: ['react', 'react-dom', 'gsap', '@gsap/react']
  },
  server: { fs: { allow: ['..'] } },
  build: { outDir: 'dist', assetsInlineLimit: 100000000, cssCodeSplit: false }
});
