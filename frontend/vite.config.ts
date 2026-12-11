import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import tailwindcss from '@tailwindcss/vite'
import { resolve } from 'path'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')

  return {
    plugins: [vue(), tailwindcss()],

    resolve: {
      alias: {
        '@': resolve(__dirname, 'src'),
      },
    },

    server: {
      // 允许外部地址访问 Vite 服务
      host: '0.0.0.0',

      port: 3000,

      // 防止端口被占用时自动跳到其他端口
      strictPort: true,

      proxy: {
        '/api': {
          target: env.VITE_API_PROXY_TARGET || 'http://localhost:8002',
          changeOrigin: true,
        },
      },
    },
  }
})
