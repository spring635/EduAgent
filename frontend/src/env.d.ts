/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string
  readonly VITE_API_PROXY_TARGET?: string
  readonly VITE_API_TIMEOUT?: string
  readonly VITE_USE_MOCK?: string
  readonly VITE_MOCK_AUTH?: string
  readonly VITE_MOCK_PROFILE?: string
  readonly VITE_MOCK_GOALS?: string
  readonly VITE_MOCK_GENERATION?: string
  readonly VITE_MOCK_COURSE?: string
  readonly VITE_MOCK_LEARNING?: string
  readonly VITE_MOCK_ADMIN?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

declare module '*.vue' {
  import type { DefineComponent } from 'vue'
  const component: DefineComponent<object, object, unknown>
  export default component
}
