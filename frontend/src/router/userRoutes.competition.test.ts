import { describe, expect, it } from 'vitest'
import { userRoutes } from './userRoutes'

function routeMetaByName() {
  const root = userRoutes.find((route) => route.path === '/')
  const children = root?.children ?? []
  return new Map(children.map((route) => [route.name, route.meta]))
}

describe('user route auth matrix', () => {
  it('keeps public preview routes open and protects personalized routes', () => {
    const meta = routeMetaByName()

    expect(meta.get('UserHome')?.requiresAuth).toBe(false)
    expect(meta.get('HotCourses')?.requiresAuth).toBe(false)
    expect(meta.get('Generation')?.requiresAuth).toBe(false)
    expect(meta.get('CourseSlides')?.requiresAuth).toBe(false)
    expect(meta.get('CoursePractice')?.requiresAuth).toBe(false)
    expect(meta.get('CourseTest')?.requiresAuth).toBe(false)
    expect(meta.get('CoursePath')?.requiresAuth).toBe(false)
    expect(meta.get('MyCourses')?.requiresAuth).toBe(false)
    expect(meta.get('LearningCenter')?.requiresAuth).toBe(false)
    expect(meta.get('UserNotFound')?.requiresAuth).toBe(false)

    expect(meta.get('Questionnaire')?.requiresAuth).toBe(true)
    expect(meta.get('Profile')?.requiresAuth).toBe(true)
    expect(meta.get('GenerationTask')?.requiresAuth).toBe(true)
    expect(meta.get('GenerationCollaboration')?.requiresAuth).toBe(true)
    expect(meta.get('LearningRecords')?.requiresAuth).toBe(true)
    expect(meta.get('LearningReport')?.requiresAuth).toBe(true)
    expect(meta.get('ReviewMemory')?.requiresAuth).toBe(true)
    expect(meta.get('Feedback')?.requiresAuth).toBe(true)
    expect(meta.get('CourseTutor')?.requiresAuth).toBe(true)
    expect(meta.get('CourseTools')?.requiresAuth).toBe(true)
    expect(meta.get('Recommendations')?.requiresAuth).toBe(true)
    expect(meta.get('LearningNotes')?.requiresAuth).toBe(true)
    expect(meta.get('WrongAnswers')?.requiresAuth).toBe(true)
    expect(meta.get('WrongBook')?.requiresAuth).toBe(true)
    expect(meta.get('ScenePlay')?.requiresAuth).toBe(true)
    expect(meta.get('UserSettings')?.requiresAuth).toBe(true)
  })

  it('keeps all user-side entries explicitly routed', () => {
    const root = userRoutes.find((route) => route.path === '/')
    const children = root?.children ?? []
    const paths = new Set(children.map((route) => route.path))

    expect(userRoutes.map((route) => route.path)).toEqual(expect.arrayContaining(['/login', '/register', '/']))
    expect(paths.size).toBe(28)
    expect(paths).toEqual(new Set([
      '', 'hot-courses', 'questionnaire', 'profile', 'generation', 'generation/0',
      'generation/:taskId',
      'generation/:taskId/collaboration',
      'courses/:courseId', 'courses/:courseId/slides', 'courses/:courseId/practice',
      'courses/:courseId/test', 'courses/:courseId/path', 'courses/:courseId/tutor',
      'courses/:courseId/tools',
      'courses/:courseId/scenes/:sceneId',
      'my-courses', 'learning-center', 'learning-records', 'learning-report', 'review-memory',
      'recommendations', 'learning-notes', 'wrong-answers', 'wrong-book', 'settings',
      'feedback/:courseId', ':pathMatch(.*)*',
    ]))
  })
})
