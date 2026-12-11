import type { RouteRecordRaw } from 'vue-router'

const adminMeta = (title: string) => ({ requiresAuth: true, role: 'admin', title })

/** 管理端路由：canonical 路径优先，历史路径仅做可追溯的兼容跳转。 */
export const adminRoutes: RouteRecordRaw[] = [
  {
    path: '/admin/login',
    name: 'AdminLogin',
    component: () => import('@/views/auth/Login.vue'),
    meta: { requiresAuth: false, title: '管理端登录' },
  },
  {
    path: '/admin/forbidden',
    name: 'AdminForbidden',
    component: () => import('@/views/admin/AdminForbidden.vue'),
    meta: { requiresAuth: true, title: '禁止访问' },
  },
  {
    path: '/admin',
    component: () => import('@/layouts/AdminLayout.vue'),
    meta: adminMeta('管理端'),
    children: [
      { path: '', redirect: '/admin/dashboard' },
      { path: 'dashboard', name: 'AdminDashboard', component: () => import('@/views/admin/Dashboard.vue'), meta: adminMeta('总览') },
      { path: 'generation-tasks', name: 'AdminGenerationTasks', component: () => import('@/views/admin/GenerationTasks.vue'), meta: adminMeta('生成任务') },
      { path: 'generation-tasks/:taskId', name: 'AdminGenerationTaskDetail', component: () => import('@/views/admin/GenerationTaskDetail.vue'), meta: adminMeta('生成任务详情') },
      { path: 'agents', name: 'AdminAgents', component: () => import('@/views/admin/Agents.vue'), meta: adminMeta('Agent 运行') },
      { path: 'agent-runs', name: 'AdminAgentRuns', component: () => import('@/views/admin/AgentRuns.vue'), meta: adminMeta('Agent 运行列表') },
      { path: 'agent-runs/:runId', name: 'AdminAgentRunDetail', component: () => import('@/views/admin/AgentRunDetail.vue'), meta: adminMeta('Agent 运行详情') },
      { path: 'audit-logs', name: 'AdminAuditLogs', component: () => import('@/views/admin/AuditLogs.vue'), meta: adminMeta('审计中心') },
      { path: 'audit-logs/:eventId', name: 'AdminAuditLogDetail', component: () => import('@/views/admin/AuditLogDetail.vue'), meta: adminMeta('审计事件详情') },
      { path: 'courses', name: 'AdminCourses', component: () => import('@/views/admin/Courses.vue'), meta: adminMeta('课程资源') },
      { path: 'courses/:courseId', name: 'AdminCourseDetail', component: () => import('@/views/admin/CourseDetail.vue'), meta: adminMeta('课程详情') },
      { path: 'resources', name: 'AdminResources', component: () => import('@/views/admin/Resources.vue'), meta: adminMeta('资料资源') },
      { path: 'knowledge-bases', name: 'AdminKnowledgeBases', component: () => import('@/views/admin/KnowledgeBases.vue'), meta: adminMeta('知识库') },
      { path: 'knowledge-bases/:knowledgeBaseId', name: 'AdminKnowledgeBaseDetail', component: () => import('@/views/admin/KnowledgeBaseDetail.vue'), meta: adminMeta('知识库详情') },
      { path: 'users', name: 'AdminUsers', component: () => import('@/views/admin/Users.vue'), meta: adminMeta('用户') },
      { path: 'users/:userId', name: 'AdminUserDetail', component: () => import('@/views/admin/UserDetail.vue'), meta: adminMeta('用户详情') },
      { path: 'roles', name: 'AdminRoles', component: () => import('@/views/admin/Roles.vue'), meta: adminMeta('固定权限') },
      { path: 'system-settings', name: 'AdminSystemSettings', component: () => import('@/views/admin/SystemSettings.vue'), meta: adminMeta('系统状态') },
      { path: 'operations', name: 'AdminOperations', component: () => import('@/views/admin/Operations.vue'), meta: adminMeta('运营指标') },

      // ---- Stage 12B 受控运营 ----
      { path: 'knowledge/operations', name: 'AdminKnowledgeOperations', component: () => import('@/views/admin/KnowledgeOperations.vue'), meta: adminMeta('知识运营') },
      { path: 'test-items/operations', name: 'AdminTestItemsOperations', component: () => import('@/views/admin/TestItemsOperations.vue'), meta: adminMeta('测试用例') },

      // ---- Stage 12A 只读治理 ----
      { path: 'governance/overview', name: 'AdminGovernanceOverview', component: () => import('@/views/admin/GovernanceOverview.vue'), meta: adminMeta('治理总览') },
      { path: 'governance/documents', name: 'AdminGovernanceDocuments', component: () => import('@/views/admin/GovernanceDocuments.vue'), meta: adminMeta('知识文档') },
      { path: 'governance/documents/:documentId', name: 'AdminGovernanceDocumentDetail', component: () => import('@/views/admin/GovernanceDocumentDetail.vue'), meta: adminMeta('知识文档详情') },
      { path: 'governance/chunks', name: 'AdminGovernanceChunks', component: () => import('@/views/admin/GovernanceChunks.vue'), meta: adminMeta('规范分块') },
      { path: 'governance/index-versions', name: 'AdminGovernanceIndexVersions', component: () => import('@/views/admin/GovernanceIndexVersions.vue'), meta: adminMeta('索引版本') },
      { path: 'governance/retrieval-runs', name: 'AdminGovernanceRetrievalRuns', component: () => import('@/views/admin/GovernanceRetrievalRuns.vue'), meta: adminMeta('检索运行') },
      { path: 'governance/multi-agent-tasks', name: 'AdminGovernanceMultiAgentTasks', component: () => import('@/views/admin/GovernanceMultiAgentTasks.vue'), meta: adminMeta('多智能体任务') },
      { path: 'governance/review-logs', name: 'AdminGovernanceReviewLogs', component: () => import('@/views/admin/GovernanceReviewLogs.vue'), meta: adminMeta('复习决策日志') },
      { path: 'governance/learner-profiles', name: 'AdminGovernanceLearnerProfiles', component: () => import('@/views/admin/GovernanceLearnerProfiles.vue'), meta: adminMeta('学习者画像') },
      { path: 'governance/mastery-snapshots', name: 'AdminGovernanceMasterySnapshots', component: () => import('@/views/admin/GovernanceMasterySnapshots.vue'), meta: adminMeta('掌握度快照') },

      { path: 'agent-logs', redirect: '/admin/agents' },
      { path: 'evaluation', redirect: '/admin/operations' },
      { path: 'knowledge/documents', redirect: '/admin/resources' },
      { path: 'users/:userId/profile', redirect: (to) => `/admin/users/${String(to.params.userId)}` },
      { path: 'reviews', redirect: '/admin/audit-logs' },
      { path: 'test-items', name: 'AdminTestItemsUnavailable', component: () => import('@/views/admin/AdminUnavailable.vue'), meta: adminMeta('首期未开放') },
      { path: 'knowledge/points', name: 'AdminKnowledgePointsUnavailable', component: () => import('@/views/admin/AdminUnavailable.vue'), meta: adminMeta('首期未开放') },
      { path: ':pathMatch(.*)*', name: 'AdminNotFound', component: () => import('@/views/admin/AdminNotFound.vue'), meta: adminMeta('页面未找到') },
    ],
  },
]
