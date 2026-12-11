import { shallowMount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import PopularCourseCard from '@/components/course/PopularCourseCard.vue'
import { createPopularCourseFixtures } from '@/data/popular-course-fixtures'
import HotCourses from './HotCourses.vue'

describe('HotCourses', () => {
  it('uses the shared user-page intro contract and requested copy', () => {
    const wrapper = shallowMount(HotCourses)

    expect(wrapper.get('.ea-user-page-intro').classes()).toContain('hot-courses-page__header')
    expect(wrapper.get('#hot-courses-title').text()).toBe('热门课程')
    expect(wrapper.get('.ea-user-page-intro p').text()).toBe('发现值得开始的学习主题')
  })

  it('renders three responsive rows of popular course fixtures with metrics', () => {
    const wrapper = shallowMount(HotCourses)
    const cards = wrapper.findAllComponents(PopularCourseCard)
    const fixtures = createPopularCourseFixtures(9)

    expect(cards).toHaveLength(9)
    cards.forEach((card, index) => {
      expect(card.props('title')).toBe(fixtures[index].title)
      expect(card.props('description')).toBe(fixtures[index].description)
      expect(card.props('href')).toBe(fixtures[index].href)
      expect(card.props('source')).toBe(fixtures[index].source)
      expect(card.props('icon')).toBe(fixtures[index].icon)
      expect(card.props('viewCount')).toBe(fixtures[index].viewCount)
      expect(card.props('favoriteCount')).toBe(fixtures[index].favoriteCount)
    })
  })

  it('links every course fixture to a real external learning site', () => {
    const fixtures = createPopularCourseFixtures(9)
    const allowedSources = ['哔哩哔哩', '菜鸟教程']

    fixtures.forEach((course) => {
      expect(course.href).toMatch(/^https:\/\//)
      expect(allowedSources).toContain(course.source)
    })
  })
})
