import { createPinia, setActivePinia } from 'pinia'
import { shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import UserLayout from './UserLayout.vue'
import AppHeader from '@/components/layout/AppHeader.vue'
import { userNavItems } from '@/config/navigation'

const runtimeMocks = vi.hoisted(() => ({
  notices: [] as Array<{ notice: string }>,
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ name: 'UserHome', path: '/', fullPath: '/' }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}))

vi.mock('@/api/mock-switch', () => ({
  getVisibleRuntimeNotices: () => runtimeMocks.notices,
}))

describe('UserLayout student navigation', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    runtimeMocks.notices = []
  })

  it('uses the shared EduAgent header and exposes no management entry', () => {
    const wrapper = shallowMount(UserLayout)
    expect(wrapper.findComponent(AppHeader).exists()).toBe(true)
    expect(wrapper.text()).not.toContain('管理端')
    expect(wrapper.find('a[href^="/admin"]').exists()).toBe(false)
  })

  it('uses the shared user navigation for profile, report, review memory, recommendation, notes, and wrong answers', () => {
    const wrapper = shallowMount(UserLayout)
    expect(wrapper.findComponent(AppHeader).exists()).toBe(true)
    expect(userNavItems.map((item) => item.path)).toEqual(expect.arrayContaining([
      '/profile', '/learning-report', '/review-memory', '/recommendations', '/learning-notes', '/wrong-answers',
    ]))
  })

  it('shows global runtime notices for Mock or Seed states', () => {
    runtimeMocks.notices = [
      { notice: 'generation 模块正在使用模拟数据，不是实时服务结果。' },
      { notice: '当前环境启用了 Seed 固定演示数据，不是实时服务或真实模型生成结果。' },
    ]

    const wrapper = shallowMount(UserLayout)

    expect(wrapper.text()).toContain('模拟数据')
    expect(wrapper.text()).toContain('Seed 固定演示数据')
  })
})
