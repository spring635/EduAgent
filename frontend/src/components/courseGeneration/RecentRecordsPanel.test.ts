import { shallowMount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import RecentRecordsPanel from './RecentRecordsPanel.vue'
import type { CourseGenerationRecord, CourseStatus } from '@/stores/courseGeneration'

function record(status: CourseStatus): CourseGenerationRecord {
  return {
    id: status,
    name: `RAG ${status}`,
    recentTime: '16:30',
    status,
    progress: 0,
    profile: { level: '', style: '', strengths: [], weaknesses: [] },
    steps: [],
    agentLogs: [],
    outline: [],
    resources: [],
  }
}

describe('RecentRecordsPanel', () => {
  it('renders failed and cancelled tasks as terminal instead of running', () => {
    const wrapper = shallowMount(RecentRecordsPanel, {
      props: {
        courses: [
          record('completed'),
          record('active'),
          record('failed'),
          record('cancelled'),
        ],
        currentCourseId: 'failed',
      },
      global: {
        stubs: {
          GenerationPanel: { template: '<section><slot name="action"/><slot/></section>' },
          ElIcon: true,
        },
      },
    })

    expect(wrapper.text()).toContain('已完成')
    expect(wrapper.text()).toContain('进行中')
    expect(wrapper.text()).toContain('失败')
    expect(wrapper.text()).toContain('已取消')
    expect(wrapper.text()).not.toContain('查看全部')
  })
})
