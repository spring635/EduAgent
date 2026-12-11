/**
 * "我的课程" 页面 Mock 数据
 * 后续替换为真实接口：GET /api/v1/my/courses
 */

export interface MockCourse {
  id: number
  title: string
  domain: string
  topic: string
  difficulty: 'beginner' | 'intermediate' | 'advanced'
  difficultyLabel: string
  summary: string
  status: 'learning' | 'completed' | 'archived'
  statusLabel: string
  progress: number
  createdAt: string
  updatedAt: string
  isFavorite: boolean
  tags: string[]
  generationMode?: string
  courseVariant?: 'preview' | 'personal' | 'formal'
  isPreview?: boolean
  canGenerateFull?: boolean
  canStartLearning?: boolean
}

/** 课程状态统计 */
export interface CourseStats {
  total: number
  learning: number
  completed: number
  favorites: number
}

/** 领域筛选选项 */
export const DOMAIN_OPTIONS = [
  '全部领域',
  'AI 应用开发',
  '数据工程',
  'AI 系统',
  'AI 交互',
]

/** 难度筛选选项 */
export const DIFFICULTY_OPTIONS = [
  '全部难度',
  '入门',
  '中级',
  '高级',
]

/** 状态筛选选项 */
export const STATUS_OPTIONS = [
  { key: 'all', label: '全部' },
  { key: 'learning', label: '学习中' },
  { key: 'completed', label: '已完成' },
  { key: 'archived', label: '已归档' },
]

/** 排序选项 */
export const SORT_OPTIONS = [
  { key: 'updatedAt-desc', label: '最近学习' },
  { key: 'createdAt-desc', label: '最近创建' },
  { key: 'progress-desc', label: '进度优先' },
  { key: 'progress-asc', label: '倒序排列' },
]

/** Mock 课程列表 */
export const MOCK_COURSES: MockCourse[] = [
  {
    id: 1,
    title: 'Python 数据分析入门实战',
    domain: 'AI 应用开发',
    topic: 'Python 数据分析',
    difficulty: 'beginner',
    difficultyLabel: '入门',
    summary: '从数据处理到可视化分析，掌握 Python 数据分析核心技能',
    status: 'learning',
    statusLabel: '学习中',
    progress: 62,
    createdAt: '2026-06-18 09:30',
    updatedAt: '2026-06-23 10:28',
    isFavorite: false,
    tags: ['Python', '数据分析'],
    generationMode: 'AI生成课程',
    courseVariant: 'formal',
    canStartLearning: true,
  },
  {
    id: 2,
    title: 'RAG 应用开发：知识库问答系统',
    domain: 'AI 应用开发',
    topic: 'RAG',
    difficulty: 'advanced',
    difficultyLabel: '高级',
    summary: '基于 RAG 架构构建企业级知识库问答系统',
    status: 'learning',
    statusLabel: '待生成',
    progress: 0,
    createdAt: '2026-06-22 14:12',
    updatedAt: '2026-06-22 14:12',
    isFavorite: false,
    tags: ['RAG', '大语言模型'],
    generationMode: 'AI生成课程',
    courseVariant: 'preview',
    isPreview: true,
    canGenerateFull: true,
    canStartLearning: false,
  },
  {
    id: 3,
    title: '前端开发基础到项目实战',
    domain: 'AI 交互',
    topic: '前端开发',
    difficulty: 'beginner',
    difficultyLabel: '入门',
    summary: '从基础语法到实战项目，系统掌握前端开发全流程',
    status: 'completed',
    statusLabel: '已完成',
    progress: 100,
    createdAt: '2026-06-10 12:30',
    updatedAt: '2026-06-19 16:45',
    isFavorite: true,
    tags: ['前端开发', 'HTML/CSS', 'JavaScript'],
    courseVariant: 'formal',
    canStartLearning: true,
  },
  {
    id: 4,
    title: '机器学习概念系统学习规划',
    domain: 'AI 系统',
    topic: '机器学习',
    difficulty: 'intermediate',
    difficultyLabel: '中级',
    summary: '系统梳理机器学习核心概念与算法原理',
    status: 'learning',
    statusLabel: '学习中',
    progress: 28,
    createdAt: '2026-06-15 11:20',
    updatedAt: '2026-06-20 09:15',
    isFavorite: false,
    tags: ['机器学习', '算法', '数学基础'],
    generationMode: 'AI生成课程',
    courseVariant: 'formal',
    canStartLearning: true,
  },
]
