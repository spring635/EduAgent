/**
 * 路由总入口
 */
import { createRouter, createWebHistory } from 'vue-router'
import { userRoutes } from './userRoutes'
import { adminRoutes } from './adminRoutes'
import { setupGuards } from './guards'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    ...userRoutes,
    ...adminRoutes,
  ],
})

setupGuards(router)

export default router
