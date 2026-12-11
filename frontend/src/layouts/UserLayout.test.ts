import { createPinia, setActivePinia } from 'pinia'
import { shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import AppFooter from '@/components/layout/AppFooter.vue'
import AppHeader from '@/components/layout/AppHeader.vue'
import UserLayout from './UserLayout.vue'

const route = reactive({ name: 'UserHome', path: '/', fullPath: '/', hash: '', query: {} })

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}))

describe('UserLayout student navigation', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    route.name = 'UserHome'
    route.path = '/'
    route.fullPath = '/'
  })
  it('uses the shared header and footer without exposing management navigation', () => {
    const wrapper = shallowMount(UserLayout)
    expect(wrapper.findComponent(AppHeader).exists()).toBe(true)
    expect(wrapper.findComponent(AppFooter).exists()).toBe(true)
    expect(wrapper.text()).not.toContain('管理端')
    expect(wrapper.find('a[href^="/admin"]').exists()).toBe(false)
  })

  it('lets the full profile use the complete viewport without a duplicate footer', () => {
    route.name = 'Profile'
    route.path = '/profile'
    route.fullPath = '/profile'

    const wrapper = shallowMount(UserLayout)
    expect(wrapper.findComponent(AppHeader).exists()).toBe(true)
    expect(wrapper.findComponent(AppFooter).exists()).toBe(false)
  })

  it('keeps the reference-style learning timeline free of a duplicate footer', () => {
    route.name = 'LearningRecords'
    route.path = '/learning-records'
    route.fullPath = '/learning-records'

    const wrapper = shallowMount(UserLayout)
    expect(wrapper.findComponent(AppFooter).exists()).toBe(false)
  })

  it('gives the report dashboard the full shell and no duplicate footer', () => {
    route.name = 'LearningReport'
    route.path = '/learning-report'
    route.fullPath = '/learning-report'

    const wrapper = shallowMount(UserLayout)
    expect(wrapper.find('main').classes()).toContain('user-content--learning-report')
    expect(wrapper.findComponent(AppFooter).exists()).toBe(false)
  })
})
