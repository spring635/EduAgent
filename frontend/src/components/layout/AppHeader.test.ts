import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'
import AppHeader from './AppHeader.vue'

function navLabels(wrapper: ReturnType<typeof mount>) {
  return wrapper.findAll('[data-testid="primary-nav-item"]').map((item) => item.text())
}

describe('AppHeader', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  it('shows the same five-item navigation to guests with public hot courses', () => {
    const wrapper = mount(AppHeader, {
      props: {
        isLoggedIn: false,
        displayName: '',
        activePath: '/',
        activeHash: '',
      },
    })

    expect(wrapper.text()).toContain('EduAgent')
    expect(wrapper.text()).not.toContain('EduAGent')
    expect(navLabels(wrapper)).toEqual(['首页', '热门课程', '课程生成', '我的课程', '学习中心'])
    expect(wrapper.get('[data-testid="login-link"]').text()).toBe('登录')
    expect(wrapper.get('[data-testid="register-link"]').text()).toBe('注册')
  })

  it('shows the approved five-item learner navigation after login', () => {
    const wrapper = mount(AppHeader, {
      props: {
        isLoggedIn: true,
        displayName: '学习者',
        activePath: '/learning-center',
        activeHash: '',
      },
    })

    expect(navLabels(wrapper)).toEqual(['首页', '热门课程', '课程生成', '我的课程', '学习中心'])
    expect(wrapper.get('[data-testid="learner-menu-button"]').text()).toContain('学习者')
    expect(wrapper.find('[data-testid="login-link"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="register-link"]').exists()).toBe(false)
  })

  it('lets guests navigate to the three public shells without requesting login', async () => {
    const wrapper = mount(AppHeader, {
      props: {
        isLoggedIn: false,
        displayName: '',
        activePath: '/',
        activeHash: '',
      },
    })

    const navItems = wrapper.findAll('[data-testid="primary-nav-item"]')
    expect(navItems[2].attributes('to')).toBe('/generation/0')
    expect(navItems[3].attributes('to')).toBe('/my-courses')
    expect(navItems[4].attributes('to')).toBe('/learning-center')

    await navItems[2].trigger('click')
    await navItems[3].trigger('click')
    await navItems[4].trigger('click')

    expect(wrapper.emitted('login-required')).toBeUndefined()
  })

  it('labels the learner profile entry as learning profile', async () => {
    const wrapper = mount(AppHeader, {
      props: {
        isLoggedIn: true,
        displayName: '学习者',
        activePath: '/',
        activeHash: '',
      },
    })

    await wrapper.get('[data-testid="learner-menu-button"]').trigger('click')
    expect(wrapper.get('.ea-header__profile-menu').text()).toContain('学习画像')
    expect(wrapper.get('.ea-header__profile-menu').text()).not.toContain('个人中心')
  })

  it('keeps learning center active for learning records and reports', () => {
    const wrapper = mount(AppHeader, {
      props: {
        isLoggedIn: true,
        displayName: '学习者',
        activePath: '/learning-records',
        activeHash: '',
      },
    })

    const learningNav = wrapper.findAll('[data-testid="primary-nav-item"]')
      .find((item) => item.text() === '学习中心')
    expect(learningNav?.classes()).toContain('ea-header__nav-item--active')
  })
  it('keeps learning center active on the wrong-book route', () => {
    const wrapper = mount(AppHeader, {
      props: {
        isLoggedIn: true,
        displayName: 'Learner',
        activePath: '/wrong-book',
        activeHash: '',
      },
    })

    const learningNav = wrapper.findAll('[data-testid="primary-nav-item"]').at(-1)
    expect(learningNav?.classes()).toContain('ea-header__nav-item--active')
  })
})
