import { shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AppFooter from './AppFooter.vue'

const mocks = vi.hoisted(() => ({ info: vi.fn() }))

vi.mock('element-plus', () => ({
  ElMessage: { info: mocks.info },
}))

describe('AppFooter', () => {
  beforeEach(() => {
    mocks.info.mockReset()
  })

  it('uses the shared EduAgent footer copy and links', () => {
    const wrapper = shallowMount(AppFooter)

    expect(wrapper.text()).toContain('EduAgent')
    expect(wrapper.text()).not.toContain('EduAGent')
    expect(wrapper.text()).toContain('专注于 RAG 和多智能体教育平台')
    expect(wrapper.text()).toContain('© 2025 EduAgent，保留所有权利。')
    expect(wrapper.findAll('[data-testid="footer-link"]').map((item) => item.text())).toEqual([
      '关于我们',
      '帮助中心',
      '隐私政策',
      '联系我们',
    ])
  })

  it('renders real buttons and reports unavailable content without navigation', async () => {
    const wrapper = shallowMount(AppFooter)
    const buttons = wrapper.findAll('[data-testid="footer-link"]')

    expect(buttons.every((item) => item.element.tagName === 'BUTTON')).toBe(true)
    for (const button of buttons) await button.trigger('click')
    expect(mocks.info).toHaveBeenCalledTimes(4)
    expect(mocks.info).toHaveBeenLastCalledWith('暂未添加')
  })

  it('marks every footer action with the shared large-target class', () => {
    const wrapper = shallowMount(AppFooter)
    const buttons = wrapper.findAll('[data-testid="footer-link"]')

    expect(buttons).toHaveLength(4)
    expect(buttons.every((item) => item.classes('ea-footer__link-button'))).toBe(true)
  })

  it('exposes the compact composition used by the learning-center reference', () => {
    const wrapper = shallowMount(AppFooter, {
      props: { compact: true },
    })

    expect(wrapper.get('footer').classes()).toContain('ea-footer--compact')
  })
})
