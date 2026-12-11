import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import SlideTutorPanel from './SlideTutorPanel.vue'

vi.mock('@/api/tutor', () => ({
  tutorApi: {
    createMessage: vi.fn(),
    getRequest: vi.fn(),
  },
}))

describe('SlideTutorPanel close behavior', () => {
  it('closes via v-model when the header close button is clicked', async () => {
    const wrapper = mount(SlideTutorPanel, {
      props: { modelValue: true, courseId: 7, currentSlideNo: 2 },
      attachTo: document.body,
    })
    // ElDrawer 懒渲染：等 open 状态传播后再找关闭按钮
    await flushPromises()
    await nextTick()
    await flushPromises()

    await wrapper.get('.tutor-panel__close').trigger('click')

    // 必须走 update:modelValue（v-model），只 emit close 父组件不会关
    const events = wrapper.emitted('update:modelValue')
    expect(events).toBeTruthy()
    expect(events!.at(-1)).toEqual([false])
    wrapper.unmount()
  })

  it('keeps the slides directory interactive while the drawer is open', async () => {
    const wrapper = mount(SlideTutorPanel, {
      props: { modelValue: true, courseId: 7, currentSlideNo: 2 },
      attachTo: document.body,
    })
    await flushPromises()
    await nextTick()
    await flushPromises()

    // modal=false + modalPenetrable → EP 给遮罩 wrapper 加 is-penetrable
    // （pointer-events:none），聊天时页面目录仍可点击/滚动；lockScroll=false
    // 避免 body 被加 overflow:hidden 锁死页面滚动。
    const drawer = wrapper.findComponent({ name: 'ElDrawer' })
    expect(drawer.props('modal')).toBe(false)
    expect(drawer.props('modalPenetrable')).toBe(true)
    expect(drawer.props('lockScroll')).toBe(false)
    wrapper.unmount()
  })
})
