import { describe, expect, it } from 'vitest'
import { userRoutes } from './userRoutes'

describe('userRoutes', () => {
  it('keeps hot courses public for both guests and learners', () => {
    const root = userRoutes.find((route) => route.path === '/')
    const hotCourses = root?.children?.find((route) => route.name === 'HotCourses')

    expect(hotCourses).toMatchObject({
      path: 'hot-courses',
      meta: { requiresAuth: false },
    })
  })

  it('keeps the three navigation landing shells public and protects generated task details', () => {
    const root = userRoutes.find((route) => route.path === '/')
    const generationLanding = root?.children?.find((route) => route.path === 'generation/0')
    const generatedTask = root?.children?.find((route) => route.path === 'generation/:taskId')
    const myCourses = root?.children?.find((route) => route.name === 'MyCourses')
    const learningCenter = root?.children?.find((route) => route.name === 'LearningCenter')

    expect(generationLanding?.meta?.requiresAuth).toBe(false)
    expect(generatedTask?.meta?.requiresAuth).toBe(true)
    expect(myCourses?.meta?.requiresAuth).toBe(false)
    expect(learningCenter?.meta?.requiresAuth).toBe(false)
  })

  it('keeps wrong answers canonical and redirects the legacy wrong-book alias', () => {
    const root = userRoutes.find((route) => route.path === '/')
    const wrongBook = root?.children?.find((route) => route.name === 'WrongBook')

    expect(wrongBook).toMatchObject({
      path: 'wrong-book',
      redirect: { name: 'WrongAnswers' },
      meta: { requiresAuth: true },
    })
  })

  it('exposes the collaboration route for a running task and retires the legacy immersive page', () => {
    const root = userRoutes.find((route) => route.path === '/')
    const collaboration = root?.children?.find(
      (route) => route.name === 'GenerationCollaboration',
    )
    const immersive = root?.children?.find(
      (route) => route.name === 'GenerationImmersive',
    )

    expect(collaboration).toMatchObject({
      path: 'generation/:taskId/collaboration',
      meta: { requiresAuth: true },
    })
    // 旧沉浸式学习页已移除：学习入口统一跳转完整课程课件页（CourseSlides）。
    expect(immersive).toBeUndefined()
  })
})
