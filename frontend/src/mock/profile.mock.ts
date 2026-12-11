/**
 * 学习画像问卷 Mock 数据
 */

import type {
  QuestionnaireConfig,
  QuestionnaireAnswers,
  ProfileResult,
} from '@/types/profile'

/** 问卷配置 */
export const questionnaireConfig: QuestionnaireConfig = {
  version: 'v1.0',
  questions: [
    {
      key: 'education_level',
      title: '你的学历阶段是？',
      type: 'single',
      required: true,
      options: ['高中/中专', '专科', '本科', '研究生', '博士', '其他'],
    },
    {
      key: 'major',
      title: '你的专业方向是？',
      type: 'single',
      required: true,
      options: [
        '计算机科学与技术',
        '软件工程',
        '人工智能',
        '数据科学',
        '电子信息',
        '自动化',
        '非计算机专业',
        '其他',
      ],
    },
    {
      key: 'current_level',
      title: '你当前的基础水平是？',
      type: 'single',
      required: true,
      options: [
        '零基础，从未接触过编程',
        '了解基础语法，能写简单程序',
        '能完成小型项目',
        '有较完整项目经验',
        '有企业级项目经验',
      ],
    },
    {
      key: 'interest_fields',
      title: '你对哪些领域感兴趣？（可多选）',
      type: 'multiple',
      required: true,
      options: [
        'Python 开发',
        'RAG 应用开发',
        '智能体（Agent）开发',
        'Prompt 工程',
        '前端开发',
        '数据分析',
        '大模型微调',
        '向量数据库',
        '知识库问答系统',
        '前端项目工程化',
      ],
    },
    {
      key: 'weekly_time',
      title: '你每周可投入多少学习时间？',
      type: 'single',
      required: false,
      options: ['1-3 小时', '3-5 小时', '5-10 小时', '10-20 小时', '20 小时以上'],
    },
    {
      key: 'learning_preference',
      title: '你偏好的学习方式是？（可多选）',
      type: 'multiple',
      required: false,
      options: ['图文教程', '视频课程', '实操练习', '项目驱动', '考试测评', '互动问答'],
    },
    {
      key: 'expected_outcome',
      title: '你期望的学习成果是？',
      type: 'single',
      required: false,
      options: [
        '了解基本概念',
        '能完成一个可运行的 Demo',
        '能独立完成项目',
        '达到就业水平',
        '成为领域专家',
      ],
    },
    {
      key: 'career_direction',
      title: '你的职业发展方向是？',
      type: 'single',
      required: false,
      options: [
        'AI 应用开发工程师',
        '前端开发工程师',
        '后端开发工程师',
        '全栈开发工程师',
        '数据分析师',
        '算法工程师',
        '产品经理',
        '其他',
      ],
    },
    {
      key: 'need_practice',
      title: '你是否需要项目实战环节？',
      type: 'single',
      required: false,
      options: ['非常需要，实战是学习的核心', '需要，但不作为重点', '不需要，概念理解即可'],
    },
    {
      key: 'need_certificate',
      title: '你是否需要考试或证书导向的学习？',
      type: 'single',
      required: false,
      options: ['需要，以考促学', '不需要，实用为主', '视情况而定'],
    },
  ],
}

/** 默认问卷答案（用于初始化表单） */
export const defaultAnswers: QuestionnaireAnswers = {
  education_level: '',
  major: '',
  current_level: '',
  interest_fields: [],
  weekly_time: '',
  learning_preference: [],
  expected_outcome: '',
  career_direction: '',
  need_practice: '',
  need_certificate: '',
}

/** Mock 画像结果 */
export const mockProfileResult: ProfileResult = {
  goal_summary:
    '希望在 5-10 小时/周的学习时间内，掌握 RAG 应用开发和智能体开发技能，最终能独立完成一个知识库问答系统项目，职业方向为 AI 应用开发工程师。',

  ability_profile: {
    strong_points: ['Python 基础语法', 'HTML/CSS 前端基础', 'AI 工具使用'],
    weak_points: ['RAG 流程理解', '向量数据库', '项目部署', '检索效果评估'],
    ability_scores: [
      { dimension: 'Python 基础', score: 75 },
      { dimension: '大模型基础', score: 55 },
      { dimension: 'RAG 理解', score: 30 },
      { dimension: '向量数据库', score: 20 },
      { dimension: '前端基础', score: 65 },
      { dimension: '项目实战', score: 35 },
    ],
  },

  preference_tags: [
    { label: '图文教程', type: 'method' },
    { label: '实操练习', type: 'method' },
    { label: '项目驱动', type: 'style' },
    { label: '5-10 小时/周', type: 'time' },
    { label: '实战导向', type: 'output' },
  ],

  learning_path: [
    {
      order: 1,
      title: 'RAG 基础概念',
      description: '理解检索增强生成的核心原理和适用场景',
      status: 'current',
      recommended_duration: '1-2 周',
    },
    {
      order: 2,
      title: '文档切分与 Embedding',
      description: '学习文档处理和文本向量化技术',
      status: 'pending',
      recommended_duration: '1-2 周',
    },
    {
      order: 3,
      title: '向量数据库实战',
      description: '掌握 Chroma/FAISS 等向量数据库的使用',
      status: 'pending',
      recommended_duration: '2 周',
    },
    {
      order: 4,
      title: '最小 RAG Demo 搭建',
      description: '从零搭建一个可运行的知识库问答 Demo',
      status: 'pending',
      recommended_duration: '2-3 周',
    },
    {
      order: 5,
      title: '检索优化与评估',
      description: '学习检索策略优化和效果评估方法',
      status: 'pending',
      recommended_duration: '2 周',
    },
    {
      order: 6,
      title: '智能体应用开发',
      description: '学习 Agent 设计模式和多 Agent 协作',
      status: 'pending',
      recommended_duration: '3-4 周',
    },
  ],

  improvement_suggestions: [
    {
      title: '补充向量数据库知识',
      description: '当前向量数据库评分较低，建议先学习向量检索原理和 Chroma/FAISS 等工具的使用。',
      priority: 'high',
    },
    {
      title: '加强 RAG 流程理解',
      description: '建议通过图文教程理解 RAG 的完整流程：文档加载 → 切分 → 向量化 → 检索 → 生成。',
      priority: 'high',
    },
    {
      title: '提升项目实战能力',
      description: '当前项目实战经验不足，建议在学习过程中完成至少 2 个完整的项目实操。',
      priority: 'medium',
    },
    {
      title: '了解模型部署基础',
      description: '学习基础的模型部署知识，包括 API 封装、服务部署和性能优化。',
      priority: 'low',
    },
  ],

  recommended_courses: [
    {
      title: 'RAG 应用开发入门到实战',
      domain: 'AI 应用开发',
      difficulty: '入门到中级',
      reason: '匹配你的学习目标和当前基础',
    },
    {
      title: '向量数据库专项实操',
      domain: 'AI 应用开发',
      difficulty: '入门',
      reason: '针对你的能力短板进行补充',
    },
    {
      title: '智能体工作流设计',
      domain: 'AI 应用开发',
      difficulty: '中级',
      reason: '为你的职业发展方向做准备',
    },
  ],

  updated_at: '2026-06-05T10:00:00',
}
