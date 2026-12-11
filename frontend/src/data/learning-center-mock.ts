/**
 * "学习中心" 页面 Mock 数据
 * 后续可分别替换为课程、学习路径、学习记录、推荐资源接口。
 */

import { MOCK_COURSES } from './my-courses-mock'
import { MOCK_RECORDS, MOCK_STATS } from './learning-records-mock'

export type LearningPathStatus = 'completed' | 'current' | 'next' | 'pending'
export type ResourceEntryType = 'slides' | 'practice' | 'test' | 'path' | 'review'

export interface LearningPathStage {
  id: string
  title: string
  description: string
  status: LearningPathStatus
}

export interface LearningResourceEntry {
  id: ResourceEntryType
  title: string
  description: string
  status: string
  metric: string
  route: string
}

export interface LearningTodo {
  id: string
  title: string
  description: string
  status: 'pending' | 'accepted' | 'ignored' | 'snoozed' | 'completed' | 'withdrawn'
  metric: string
  route: string
}

export interface LearningRecommendation {
  id: number
  title: string
  reason: string
  tag: string
  route: string
}

export const LEARNING_CENTER_COURSES = MOCK_COURSES
export const LEARNING_CENTER_RECORDS = MOCK_RECORDS
export const LEARNING_CENTER_STATS = MOCK_STATS

export const LEARNING_PATH_STAGES: LearningPathStage[] = [
  {
    id: 'course-start',
    title: '课程启动',
    description: '包含机器学习导论、环境配置、Python 数据分析工具箱基础操作。',
    status: 'completed',
  },
  {
    id: 'core-content',
    title: '核心内容学习',
    description: '掌握回归分析、支持向量机、决策树、集成学习以及特征提取与选择。',
    status: 'current',
  },
  {
    id: 'practice-project',
    title: '实操项目',
    description: '实战房产价格预测模型与信用卡反欺诈分类系统。',
    status: 'pending',
  },
  {
    id: 'stage-test',
    title: '分阶测试',
    description: '通过理论测评和实机任务检验知识盲区。',
    status: 'pending',
  },
  {
    id: 'summary',
    title: '总结提升',
    description: '完成模型调参、报告撰写和课程总结。',
    status: 'pending',
  },
]

export const LEARNING_RESOURCE_ENTRIES: LearningResourceEntry[] = [
  {
    id: 'slides',
    title: '网页课堂课件',
    description: '浏览器内呈现的结构化学习课件',
    status: '学习中',
    metric: '进度 60%',
    route: '/courses/1/slides',
  },
  {
    id: 'practice',
    title: '实操指南',
    description: '步骤化实操指导与环境配置说明',
    status: '进行中',
    metric: '已解锁',
    route: '/courses/1/practice',
  },
  {
    id: 'test',
    title: '分阶题目',
    description: '按阶段设计的练习题，巩固所学知识',
    status: '待完成',
    metric: '阶段二',
    route: '/courses/1/test',
  },
  {
    id: 'review',
    title: '更多资源',
    description: '代码示例 / 学习笔记 / 审校报告',
    status: '已通过',
    metric: '更多资源',
    route: '/courses/1',
  },
]

export const LEARNING_TODOS: LearningTodo[] = [
  {
    id: 'feature-video',
    title: '完成“特征工程”视频学习',
    description: 'Mock 动态推荐任务，仅用于演示界面。',
    status: 'pending',
    metric: '预计 25 分钟',
    route: '/courses/1/slides',
  },
  {
    id: 'feature-code',
    title: '运行特征缩放代码示例',
    description: 'Mock 动态推荐任务，仅用于演示界面。',
    status: 'pending',
    metric: '预计 15 分钟',
    route: '/courses/1/practice',
  },
  {
    id: 'stage-test',
    title: '完成分阶测试 · 阶段二',
    description: 'Mock 动态推荐任务，仅用于演示界面。',
    status: 'pending',
    metric: '预计 20 分钟',
    route: '/courses/1/test',
  },
]

export const NEXT_RECOMMENDATIONS: LearningRecommendation[] = [
  {
    id: 2,
    title: '推荐下一步：强化学习 · 特征工程专题',
    reason: '通过案例与练习深入理解特征处理方法，提升模型效果。',
    tag: '特征工程',
    route: '/courses/2',
  },
  {
    id: 5,
    title: 'AI 导学建议',
    reason: '继续学习特征工程内容，并完成对应代码练习。',
    tag: '模型评估',
    route: '/courses/5',
  },
]
