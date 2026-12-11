import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import CourseResult from './CourseResult.vue'

const baseCourse = {
  courseId: 91,
  generationMode: 'full',
  isPreview: false,
  title: 'RAG 个人课程',
  description: '面向当前学习者的完整课程。',
  targetAudience: '后端开发者',
  learningGoals: ['完成一个可运行的 RAG 服务'],
  chapters: [],
  resources: [],
  tasks: [],
  canStartLearning: true,
}

describe('CourseResult', () => {
  it('labels a personal result as private learning content rather than a formal course', () => {
    const wrapper = mount(CourseResult, {
      props: {
        course: {
          ...baseCourse,
          courseVariant: 'personal',
        },
      },
    })

    expect(wrapper.getComponent({ name: 'ContentCard' }).props('title')).toBe('个人学习课程已生成')
    expect(wrapper.getComponent({ name: 'StatusTag' }).props('label')).toBe('个人学习课程')
    expect(wrapper.text()).not.toContain('正式课程生成结果')
  })

  it('keeps formal and preview labels distinct', () => {
    const formal = mount(CourseResult, {
      props: { course: { ...baseCourse, courseVariant: 'formal' } },
    })
    const preview = mount(CourseResult, {
      props: {
        course: {
          ...baseCourse,
          generationMode: 'project_fast',
          courseVariant: 'preview',
          isPreview: true,
          canStartLearning: false,
        },
      },
    })

    expect(formal.getComponent({ name: 'ContentCard' }).props('title')).toBe('正式课程生成结果')
    expect(formal.getComponent({ name: 'StatusTag' }).props('label')).toBe('正式课程')
    expect(preview.getComponent({ name: 'ContentCard' }).props('title')).toBe('课程预览已生成')
    expect(preview.getComponent({ name: 'StatusTag' }).props('label')).toBe('预览版')
  })
})
