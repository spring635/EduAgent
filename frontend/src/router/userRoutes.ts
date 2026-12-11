import type { RouteRecordRaw } from 'vue-router'

/**
 * 用户端路由配置
 */
export const userRoutes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/views/auth/Login.vue'),
    meta: { requiresAuth: false },
  },
  {
    path: '/register',
    name: 'Register',
    component: () => import('@/views/auth/Register.vue'),
    meta: { requiresAuth: false },
  },
  {
    path: '/',
    component: () => import('@/layouts/UserLayout.vue'),
    meta: { requiresAuth: false },
    children: [
      {
        path: '',
        name: 'UserHome',
        component: () => import('@/views/user/Home.vue'),
        meta: { requiresAuth: false },
      },
      {
        path: 'hot-courses',
        name: 'HotCourses',
        component: () => import('@/views/user/HotCourses.vue'),
        meta: { requiresAuth: false },
      },
      {
        path: 'questionnaire',
        name: 'Questionnaire',
        component: () => import('@/views/user/Questionnaire.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: 'profile',
        name: 'Profile',
        component: () => import('@/views/user/Profile.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: 'generation',
        redirect: '/generation/0',
        meta: { requiresAuth: false },
      },
      {
        path: 'generation/0',
        name: 'Generation',
        component: () => import('@/views/user/Generation.vue'),
        meta: { requiresAuth: false },
      },
      {
        path: 'generation/:taskId',
        name: 'GenerationTask',
        component: () => import('@/views/user/Generation.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: 'generation/:taskId/collaboration',
        name: 'GenerationCollaboration',
        component: () => import('@/views/user/GenerationCollaboration.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: 'courses/:courseId',
        redirect: { name: 'CourseSlides' },
      },
      {
        path: 'courses/:courseId/slides',
        name: 'CourseSlides',
        component: () => import('@/views/user/CourseSlides.vue'),
        meta: { requiresAuth: false },
      },
      {
        path: 'courses/:courseId/practice',
        name: 'CoursePractice',
        component: () => import('@/views/user/CoursePractice.vue'),
        meta: { requiresAuth: false },
      },
      {
        path: 'courses/:courseId/test',
        name: 'CourseTest',
        component: () => import('@/views/user/CourseTest.vue'),
        meta: { requiresAuth: false },
      },
      {
        path: 'courses/:courseId/path',
        name: 'CoursePath',
        component: () => import('@/views/user/CoursePath.vue'),
        meta: { requiresAuth: false },
      },
      {
        path: 'courses/:courseId/tutor',
        name: 'CourseTutor',
        component: () => import('@/views/user/TutorView.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: 'courses/:courseId/tools',
        name: 'CourseTools',
        component: () => import('@/views/user/CourseTools.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: 'my-courses',
        name: 'MyCourses',
        component: () => import('@/views/user/MyCourses.vue'),
        meta: { requiresAuth: false },
      },
      {
        path: 'learning-center',
        name: 'LearningCenter',
        component: () => import('@/views/user/LearningCenter.vue'),
        meta: { requiresAuth: false },
      },
      {
        path: 'learning-records',
        name: 'LearningRecords',
        component: () => import('@/views/user/LearningRecords.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: 'learning-report',
        name: 'LearningReport',
        component: () => import('@/views/user/LearningReport.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: 'review-memory',
        name: 'ReviewMemory',
        component: () => import('@/views/user/ReviewMemory.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: 'recommendations',
        name: 'Recommendations',
        component: () => import('@/views/user/Recommendations.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: 'learning-notes',
        name: 'LearningNotes',
        component: () => import('@/views/user/LearningNotes.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: 'wrong-answers',
        name: 'WrongAnswers',
        component: () => import('@/views/user/WrongAnswers.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: 'settings',
        name: 'UserSettings',
        component: () => import('@/views/user/UserSettings.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: 'wrong-book',
        name: 'WrongBook',
        redirect: { name: 'WrongAnswers' },
        meta: { requiresAuth: true },
      },
      {
        path: 'feedback/:courseId',
        name: 'Feedback',
        component: () => import('@/views/user/Feedback.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: 'courses/:courseId/scenes/:sceneId',
        name: 'ScenePlay',
        component: () => import('@/views/user/ScenePlay.vue'),
        meta: { requiresAuth: true },
      },
      {
        path: ':pathMatch(.*)*',
        name: 'UserNotFound',
        component: () => import('@/views/user/UserNotFound.vue'),
        meta: { requiresAuth: false },
      },
    ],
  },
]
