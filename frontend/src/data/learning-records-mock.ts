/**
 * "学习记录" 页面 Mock 数据
 * 后续替换为真实接口：GET /api/v1/learning/records
 */

export interface LearningRecord {
  id: number
  courseId: number
  courseTitle: string
  domain: string
  learningTime: number // 学习时长（分钟）
  completionStatus: 'not_started' | 'in_progress' | 'completed'
  completionStatusLabel: string
  testScore: number | null // 测试得分（0-100）
  testCorrectRate: number | null // 正确率（0-1）
  practiceStatus: 'not_started' | 'in_progress' | 'completed'
  practiceStatusLabel: string
  weakPoints: string[] // 薄弱知识点
  feedback: string | null // 用户反馈
  systemSuggestion: string // 系统建议
  createdAt: string
  updatedAt: string
}

/** 学习记录统计 */
export interface RecordsStats {
  totalCourses: number
  totalLearningTime: string // 如 "12.5h"
  avgCorrectRate: number // 平均正确率（0-100）
  weakPoints: string[]
}

/** 筛选选项 */
export const COMPLETION_STATUS_OPTIONS = [
  { key: 'all', label: '全部状态' },
  { key: 'not_started', label: '未开始' },
  { key: 'in_progress', label: '学习中' },
  { key: 'completed', label: '已完成' },
]

export const PRACTICE_STATUS_OPTIONS = [
  { key: 'all', label: '全部实操' },
  { key: 'not_started', label: '未开始' },
  { key: 'in_progress', label: '进行中' },
  { key: 'completed', label: '已完成' },
]

export const SORT_OPTIONS = [
  { key: 'updatedAt-desc', label: '最近更新' },
  { key: 'createdAt-desc', label: '最近创建' },
  { key: 'testScore-desc', label: '得分优先' },
  { key: 'learningTime-desc', label: '时长优先' },
]

/** Mock 学习记录列表 */
export const MOCK_RECORDS: LearningRecord[] = [
  {
    id: 1,
    courseId: 1,
    courseTitle: '机器学习概念系统学习规划',
    domain: 'AI 系统',
    learningTime: 215,
    completionStatus: 'in_progress',
    completionStatusLabel: '学习中',
    testScore: 78,
    testCorrectRate: 0.78,
    practiceStatus: 'in_progress',
    practiceStatusLabel: '进行中',
    weakPoints: ['特征工程', '模型评估', '正则化'],
    feedback: '课程路径清晰，希望特征工程部分加入更多代码练习。',
    systemSuggestion: '建议继续完成特征工程视频与配套代码练习，巩固模型泛化能力。',
    createdAt: '2026-06-15',
    updatedAt: '2026-06-25',
  },
  {
    id: 2,
    courseId: 3,
    courseTitle: 'Prompt 工程实践课',
    domain: 'AI 交互',
    learningTime: 240,
    completionStatus: 'completed',
    completionStatusLabel: '已完成',
    testScore: 92,
    testCorrectRate: 0.92,
    practiceStatus: 'completed',
    practiceStatusLabel: '已完成',
    weakPoints: ['Self-Consistency'],
    feedback: '内容质量很高，实操案例很有帮助。',
    systemSuggestion: 'Prompt 基础扎实，建议学习 Agent 工作流设计，进入进阶阶段。',
    createdAt: '2026-05-10',
    updatedAt: '2026-06-01',
  },
  {
    id: 3,
    courseId: 2,
    courseTitle: '向量数据库专项实操',
    domain: '数据工程',
    learningTime: 60,
    completionStatus: 'in_progress',
    completionStatusLabel: '学习中',
    testScore: null,
    testCorrectRate: null,
    practiceStatus: 'not_started',
    practiceStatusLabel: '未开始',
    weakPoints: ['向量索引原理', '相似度计算'],
    feedback: null,
    systemSuggestion: '建议先完成基础概念学习，再进行实操练习。',
    createdAt: '2026-05-18',
    updatedAt: '2026-06-02',
  },
  {
    id: 4,
    courseId: 4,
    courseTitle: '智能体工作流设计',
    domain: 'AI 系统',
    learningTime: 30,
    completionStatus: 'in_progress',
    completionStatusLabel: '学习中',
    testScore: null,
    testCorrectRate: null,
    practiceStatus: 'not_started',
    practiceStatusLabel: '未开始',
    weakPoints: ['ReAct 模式', '工具调用'],
    feedback: null,
    systemSuggestion: '建议先理解 Agent 基础概念，再学习多 Agent 协作。',
    createdAt: '2026-05-15',
    updatedAt: '2026-05-30',
  },
  {
    id: 5,
    courseId: 5,
    courseTitle: '知识库问答系统项目实战',
    domain: 'AI 应用开发',
    learningTime: 120,
    completionStatus: 'in_progress',
    completionStatusLabel: '学习中',
    testScore: 68,
    testCorrectRate: 0.68,
    practiceStatus: 'in_progress',
    practiceStatusLabel: '进行中',
    weakPoints: ['系统部署', '性能优化'],
    feedback: '项目实战很有价值，但部署部分讲解较简略。',
    systemSuggestion: '建议补充学习系统部署相关知识，完成项目闭环。',
    createdAt: '2026-05-12',
    updatedAt: '2026-05-28',
  },
]

/** Mock 统计数据 */
export const MOCK_STATS: RecordsStats = {
  totalCourses: 5,
  totalLearningTime: '12h 35m',
  avgCorrectRate: 78,
  weakPoints: ['特征工程', '模型评估', '正则化'],
}
