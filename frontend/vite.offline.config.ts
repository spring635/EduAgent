/**
 * EduAGent 离线课程包独立构建（14A）。
 * 产物：dist/offline/index.html —— 单文件（JS/CSS 内联），供后端
 * `backend/app/data/offline_templates/offline-player.template.html` 使用。
 * 构建：vite build --config vite.offline.config.ts
 */
import { resolve } from 'path'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'
import { viteSingleFile } from 'vite-plugin-singlefile'

export default defineConfig({
  plugins: [vue(), viteSingleFile()],
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  build: {
    outDir: 'dist/offline',
    assetsInlineLimit: 100000000,
    chunkSizeWarningLimit: 100000000,
    cssCodeSplit: false,
    rollupOptions: {
      input: resolve(__dirname, 'offline/index.html'),
    },
  },
})
