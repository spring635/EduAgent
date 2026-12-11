export type MockModule =
  | 'auth'
  | 'profile'
  | 'goals'
  | 'generation'
  | 'course'
  | 'learning'
  | 'admin'

const MODULE_ENV_KEYS: Record<MockModule, string> = {
  auth: 'VITE_MOCK_AUTH',
  profile: 'VITE_MOCK_PROFILE',
  goals: 'VITE_MOCK_GOALS',
  generation: 'VITE_MOCK_GENERATION',
  course: 'VITE_MOCK_COURSE',
  learning: 'VITE_MOCK_LEARNING',
  admin: 'VITE_MOCK_ADMIN',
}

export interface MockRuntimeOverrides {
  production?: boolean
  globalValue?: string
  moduleValue?: string
}

export interface MockRuntimeState {
  module: MockModule
  requested: boolean
  enabled: boolean
  blocked: boolean
  dismissible: false
  notice: string | null
}

export interface SeedRuntimeState {
  requested: boolean
  enabled: boolean
  blocked: boolean
  dismissible: false
  notice: string | null
}

export interface SeedRuntimeOverrides {
  production?: boolean
  seedValue?: string
}

function envValue(key: string) {
  const env = import.meta.env as Record<string, string | undefined>
  return env[key]
}

export function getMockRuntimeState(
  module: MockModule,
  overrides: MockRuntimeOverrides = {},
): MockRuntimeState {
  const production = overrides.production ?? import.meta.env.PROD
  const globalValue = overrides.globalValue ?? import.meta.env.VITE_USE_MOCK
  const moduleValue = overrides.moduleValue ?? envValue(MODULE_ENV_KEYS[module])
  const requested = moduleValue === 'true'
    || (moduleValue !== 'false' && globalValue === 'true')
  const blocked = production && requested

  return {
    module,
    requested,
    enabled: requested && !blocked,
    blocked,
    dismissible: false,
    notice: blocked
      ? `生产环境已阻止 ${module} 模块的 Mock 配置；请移除 Mock 环境变量后重新构建。`
      : requested
        ? `${module} 模块正在使用模拟数据，不是实时服务结果。`
        : null,
  }
}

export function getBlockedMockRuntimeStates() {
  return (Object.keys(MODULE_ENV_KEYS) as MockModule[])
    .map((module) => getMockRuntimeState(module))
    .filter((state) => state.blocked)
}

export function getVisibleMockRuntimeStates() {
  return (Object.keys(MODULE_ENV_KEYS) as MockModule[])
    .map((module) => getMockRuntimeState(module))
    .filter((state) => Boolean(state.notice))
}

export function getSeedRuntimeState(
  overrides: SeedRuntimeOverrides = {},
): SeedRuntimeState {
  const production = overrides.production ?? import.meta.env.PROD
  const seedValue = overrides.seedValue
    ?? import.meta.env.VITE_USE_SEED
    ?? import.meta.env.VITE_RAG_DEMO_SEED
  const requested = seedValue === 'true'
  const blocked = production && requested

  return {
    requested,
    enabled: requested && !blocked,
    blocked,
    dismissible: false,
    notice: blocked
      ? '生产环境已阻止 Seed 演示配置；请移除 Seed 环境变量后重新构建。'
      : requested
        ? '当前环境启用了 Seed 固定演示数据，不是实时服务或真实模型生成结果。'
        : null,
  }
}

/**
 * 布局顶部提示条数据源：仅在 Mock/Seed 配置被生产构建拦截时展示告警。
 * 开发环境的「正在使用模拟数据」信息提示按产品要求不再展示。
 */
export function getVisibleRuntimeNotices() {
  const seedState = getSeedRuntimeState()
  return [
    ...getBlockedMockRuntimeStates(),
    ...(seedState.blocked ? [seedState] : []),
  ]
}

export function isMockEnabled(module?: MockModule) {
  if (module) return getMockRuntimeState(module).enabled
  if (import.meta.env.PROD) return false
  return import.meta.env.VITE_USE_MOCK === 'true'
}
