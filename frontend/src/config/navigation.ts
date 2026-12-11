import type { Component } from 'vue'
import {
  HomeFilled,
  DataAnalysis,
  MagicStick,
  Collection,
  Document,
  Guide,
  User,
  DataBoard,
  FolderOpened,
  Connection,
  Setting,
  TrendCharts,
  Management,
  DocumentChecked,
  Monitor,
  Files,
  Tickets,
  View,
} from '@element-plus/icons-vue'

/** 导航项类型定义 */
export interface NavItem {
  label: string
  path: string
  icon: Component
  activePrefix?: string
}

/** 用户端导航配置 — 所有用户端页面共用 */
export const userNavItems: NavItem[] = [
  { label: '首页', path: '/', icon: HomeFilled },
  { label: '学习画像', path: '/profile', icon: DataAnalysis, activePrefix: '/questionnaire' },
  { label: '课程生成', path: '/generation/0', icon: MagicStick, activePrefix: '/generation' },
  { label: '我的课程', path: '/my-courses', icon: Collection, activePrefix: '/courses' },
  { label: '学习中心', path: '/learning-center', icon: Guide },
  { label: '学习记录', path: '/learning-records', icon: Document, activePrefix: '/feedback' },
  { label: '学情报告', path: '/learning-report', icon: TrendCharts },
  { label: '复习与记忆', path: '/review-memory', icon: Connection },
  { label: '动态推荐', path: '/recommendations', icon: MagicStick },
  { label: '学习笔记', path: '/learning-notes', icon: Document },
  { label: '错题本', path: '/wrong-answers', icon: Tickets },
]

/** 管理端导航配置 — 所有管理端页面共用 */
export const adminNavItems: NavItem[] = [
  { label: '总览', path: '/admin/dashboard', icon: DataBoard },
  { label: '生成任务', path: '/admin/generation-tasks', icon: MagicStick },
  { label: 'Agent 运行', path: '/admin/agents', icon: Connection },
  { label: '审计中心', path: '/admin/audit-logs', icon: DocumentChecked },
  { label: '课程资源', path: '/admin/courses', icon: Collection },
  { label: '资料资源', path: '/admin/resources', icon: Files },
  { label: '知识库', path: '/admin/knowledge-bases', icon: FolderOpened },
  { label: '知识运营', path: '/admin/knowledge/operations', icon: Setting },
  { label: '测试用例', path: '/admin/test-items/operations', icon: Document },
  { label: '知识治理', path: '/admin/governance/documents', icon: View, activePrefix: '/admin/governance' },
  { label: '用户', path: '/admin/users', icon: User },
  { label: '固定权限', path: '/admin/roles', icon: Management },
  { label: '系统状态', path: '/admin/system-settings', icon: Setting },
  { label: '运营指标', path: '/admin/operations', icon: Monitor },
]
