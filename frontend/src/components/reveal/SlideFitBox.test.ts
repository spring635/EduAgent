import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import SlideFitBox from './SlideFitBox.vue'

/** 在具体元素实例上伪造布局尺寸（jsdom 不做布局计算，恒为 0） */
function stubSize(element: Element, box: { w: number; h: number }, scroll: { w: number; h: number }) {
  Object.defineProperty(element, 'clientWidth', { configurable: true, value: box.w })
  Object.defineProperty(element, 'clientHeight', { configurable: true, value: box.h })
  Object.defineProperty(element, 'scrollWidth', { configurable: true, value: scroll.w })
  Object.defineProperty(element, 'scrollHeight', { configurable: true, value: scroll.h })
}

function mountBox() {
  const wrapper = mount(SlideFitBox, {
    slots: {
      default: '<div class="fake-slide">内容</div>',
    },
  })
  const box = wrapper.find('.slide-fit-box').element
  const inner = wrapper.find('.slide-fit-box__inner').element
  return { wrapper, box, inner }
}

describe('SlideFitBox', () => {
  it('内容未超框时不做缩放', () => {
    const { wrapper, box, inner } = mountBox()
    stubSize(box, { w: 900, h: 500 }, { w: 0, h: 0 })
    stubSize(inner, { w: 900, h: 500 }, { w: 900, h: 480 })
    ;(wrapper.vm as { refit: () => void }).refit()
    expect((inner as HTMLElement).style.transform).toBe('')
  })

  it('内容超框时整体等比缩小并居中回正', () => {
    const { wrapper, box, inner } = mountBox()
    stubSize(box, { w: 900, h: 500 }, { w: 0, h: 0 })
    // 高度 1000/500 → scale 0.5；宽度 900/900 → 1；取最小 0.5
    stubSize(inner, { w: 900, h: 500 }, { w: 900, h: 1000 })
    ;(wrapper.vm as { refit: () => void }).refit()
    // 缩放后内容中心对齐盒中心：ty = (500-1000)/2 × 0.5 = -125
    expect((inner as HTMLElement).style.transform).toBe('translate(0px, -125px) scale(0.5)')
  })

  it('宽高超框时取更小比例', () => {
    const { wrapper, box, inner } = mountBox()
    stubSize(box, { w: 600, h: 500 }, { w: 0, h: 0 })
    stubSize(inner, { w: 600, h: 500 }, { w: 1200, h: 600 })
    // 宽 0.5、高 0.833 → 取 0.5；tx = (600-1200)/2×0.5 = -150，ty = (500-600)/2×0.5 = -25
    ;(wrapper.vm as { refit: () => void }).refit()
    expect((inner as HTMLElement).style.transform).toBe('translate(-150px, -25px) scale(0.5)')
  })

  it('画布尚未布局（尺寸为 0）时保持现状，不写入 scale', () => {
    const { wrapper, box, inner } = mountBox()
    stubSize(box, { w: 0, h: 0 }, { w: 0, h: 0 })
    stubSize(inner, { w: 0, h: 0 }, { w: 900, h: 1000 })
    ;(wrapper.vm as { refit: () => void }).refit()
    expect((inner as HTMLElement).style.transform).toBe('')
  })
})
