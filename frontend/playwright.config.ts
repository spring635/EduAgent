import { defineConfig } from '@playwright/test'

const apiPort = process.env.EDUAGENT_E2E_API_PORT ?? '8080'
const frontendPort = process.env.EDUAGENT_E2E_FRONTEND_PORT ?? '3000'
const apiBaseUrl = `http://127.0.0.1:${apiPort}`
const frontendBaseUrl = `http://127.0.0.1:${frontendPort}`
const e2eDatabaseUrl = process.env.EDUAGENT_E2E_DATABASE_URL
  ?? `sqlite:///./e2e_runtime_${process.pid}.db`
const backendPython = process.platform === 'win32'
  ? '.venv\\Scripts\\python.exe'
  : '.venv/bin/python'

/**
 * EduAgent 前端 E2E（本地接手冒烟基线）。
 *
 * - 覆盖注册、登录、我的课程，以及离线 full/personal 生成并进入学习；
 *   不替代 vitest 单元/组件测试，也不替代真实 Provider 或 formal 验收。
 * - webServer 自动拉起后端（uvicorn，LLM_PROVIDER=none）与前端（vite dev）。
 * - 需要按交接说明创建 backend/.venv 并安装 frontend/node_modules；后端使用临时 SQLite。
 * - 可通过 EDUAGENT_E2E_API_PORT / EDUAGENT_E2E_FRONTEND_PORT 避开已占用端口。
 */
export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  fullyParallel: false,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: frontendBaseUrl,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: [
    {
      command: `"${backendPython}" -m alembic upgrade head && "${backendPython}" -m uvicorn app.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd: '../backend',
      url: `${apiBaseUrl}/api/v1/health`,
      reuseExistingServer: false,
      timeout: 120_000,
      env: {
        APP_ENV: 'test',
        // Keep browser tests independent of the local development default and
        // satisfy the HS256 minimum without introducing a deployable secret.
        SECRET_KEY: 'e2e-test-secret-key-at-least-32-bytes',
        LLM_PROVIDER: 'none',
        TUTOR_PROVIDER: 'none',
        EMBEDDING_PROVIDER: 'none',
        RERANKER_PROVIDER: 'none',
        TTS_PROVIDER: 'none',
        VOICE_PROVIDER: 'none',
        // 隔离 E2E 数据库：backend 目录下专用临时库（先迁移到 head 再启动）
        DATABASE_URL: e2eDatabaseUrl,
        GENERATION_WORKER_ENABLED: 'true',
        GENERATION_WORKER_EXTERNAL: 'false',
      },
    },
    {
      command: `npm run dev -- --host 127.0.0.1 --port ${frontendPort}`,
      cwd: '.',
      url: frontendBaseUrl,
      reuseExistingServer: false,
      timeout: 120_000,
      env: {
        VITE_API_PROXY_TARGET: apiBaseUrl,
      },
    },
  ],
})
