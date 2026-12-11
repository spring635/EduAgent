/**
 * 课程生成页面 Mock 数据
 * 集中管理，后续接入真实接口时替换
 */

import type {
  AgentNode,
  CourseResult,
  UserProfileSummary,
  ChatMessage,
  GenerationHistory,
} from '@/types/generation'

/** 固定 7 个 Agent 名称（按执行顺序） */
export const AGENT_NAMES = [
  '目标识别 Agent',
  '学情诊断 Agent',
  '知识检索 Agent',
  '决策规划 Agent',
  '课程生成 Agent',
  '实操与测试 Agent',
  '审核纠偏 Agent',
] as const

/** 生成初始 Agent 节点列表 */
export function createInitialAgents(): AgentNode[] {
  return AGENT_NAMES.map((name, index) => ({
    id: `agent-${index}`,
    name,
    status: index === 0 ? 'waiting' : 'waiting',
    summary: '',
  }))
}

/** Mock 用户画像摘要 */
export const MOCK_USER_PROFILE: UserProfileSummary = {
  goal: '掌握 RAG 应用开发技能，构建知识库问答系统',
  level: '入门阶段',
  strengths: ['Python 基础', 'AI 工具使用', '前端开发'],
  weaknesses: ['RAG 流程设计', '向量数据库', '检索效果评估'],
  preference: '项目实操为主，概念理解为辅',
  recommendation: 'RAG 应用开发 → Agent 开发 → 系统架构',
}

/** Mock 推荐学习策略 */
export const MOCK_LEARNING_STRATEGIES = [
  '建议以项目驱动方式学习，通过实际搭建 Demo 巩固理论',
  '先掌握 RAG 基础概念，再逐步深入到向量数据库和检索优化',
  '结合你的前端优势，可以尝试全栈式 RAG 应用开发',
]

/** Mock 能力短板提示 */
export const MOCK_WEAKNESSES = [
  { label: 'RAG 流程', level: '需加强' },
  { label: '向量数据库', level: '待学习' },
  { label: '检索效果评估', level: '待学习' },
]

/** Mock 历史生成记录 */
export const MOCK_GENERATION_HISTORY: GenerationHistory[] = [
  { id: 1, title: 'RAG 应用开发入门到实战', createdAt: '2026-06-01', status: 'completed' },
  { id: 2, title: 'Prompt 工程实践课', createdAt: '2026-05-25', status: 'completed' },
  { id: 3, title: 'Agent 工作流设计', createdAt: '2026-05-18', status: 'failed' },
]

/** Mock 课程生成结果 */
export const MOCK_COURSE_RESULT: CourseResult = {
  title: 'RAG 应用开发入门到实战',
  description:
    '本课程从 RAG 基础概念出发，系统讲解检索增强生成技术的核心原理与实践方法。通过项目驱动的学习方式，帮助你从零构建一个完整的知识库问答系统，掌握 LangChain 框架、向量数据库和检索优化等关键技术。',
  targetAudience: '有一定 Python 基础、对 AI 应用开发感兴趣的学习者',
  learningGoals: [
    '理解 RAG 技术的核心原理与适用场景',
    '掌握文档切分、Embedding 和向量数据库的基本操作',
    '能够使用 LangChain 框架构建 RAG 应用',
    '了解检索优化策略和性能评估方法',
    '独立完成一个知识库问答 Demo 项目',
  ],
  chapters: [
    {
      title: '第一章：RAG 是什么',
      sections: ['RAG 核心概念', '结合检索与生成', 'RAG 应用场景'],
    },
    {
      title: '第二章：RAG 核心组件',
      sections: ['文档切分策略', '文本向量化表示', '向量数据库基础'],
    },
    {
      title: '第三章：数据处理与嵌入',
      sections: ['数据清洗与预处理', 'Embedding 模型选择', '向量化最佳实践'],
    },
    {
      title: '第四章：向量数据库实战',
      sections: ['ChromaDB 快速上手', 'FAISS 实战应用', '向量索引与查询'],
    },
    {
      title: '第五章：检索与生成',
      sections: ['检索策略设计', '上下文组装', '生成提示词设计'],
    },
    {
      title: '第六章：性能优化与评估',
      sections: ['检索质量评估', '响应速度优化', '成本优化策略'],
    },
    {
      title: '第七章：总结复盘',
      sections: ['课程回顾', '进阶学习方向', '项目实战总结'],
    },
  ],
  resources: [
    { title: 'LangChain 官方文档', type: '文档', url: 'https://python.langchain.com/' },
    { title: 'ChromaDB 使用指南', type: '文档', url: 'https://docs.trychroma.com/' },
    { title: 'RAG 应用开发视频教程', type: '视频', url: '#' },
  ],
  tasks: [
    {
      title: '搭建开发环境',
      description: '安装 Python、LangChain、ChromaDB 等必要工具',
      type: 'practice',
    },
    {
      title: '实现文档切分模块',
      description: '编写代码实现 PDF/TXT 文档的自动切分功能',
      type: 'practice',
    },
    {
      title: '构建向量数据库',
      description: '使用 ChromaDB 存储文档的向量表示',
      type: 'practice',
    },
    {
      title: '开发问答 Demo',
      description: '整合各模块，实现一个完整的知识库问答系统',
      type: 'practice',
    },
  ],
}

/** Mock 对话消息 */
export const MOCK_CHAT_MESSAGES: ChatMessage[] = [
  {
    id: 'msg-1',
    role: 'user',
    content: '我想学习 RAG 应用开发，完成一个知识库问答 Demo',
    timestamp: '2026-06-05 10:00',
  },
  {
    id: 'msg-2',
    role: 'ai',
    content:
      '好的！我已理解你的学习目标。让我先为你分析当前水平，然后规划合适的学习路径。\n\n根据你之前的学习记录，你有 Python 和前端开发基础，非常适合从 RAG 应用开发入手。我会为你生成一个从基础概念到项目实战的完整课程包。',
    timestamp: '2026-06-05 10:00',
  },
]

/**
 * Mock 生成过程：模拟 Agent 按顺序逐个执行
 * @param agents 初始 Agent 列表
 * @returns Promise<AgentNode[]> 执行完成后的 Agent 列表
 */
export async function mockGenerateAgents(
  agents: AgentNode[]
): Promise<AgentNode[]> {
  const result = [...agents]
  const summaries = [
    '已识别学习目标：RAG 应用开发，构建知识库问答系统',
    '诊断完成：Python 基础良好，RAG 相关知识需系统学习',
    '检索到 15 篇相关文档，覆盖 RAG 基础、向量数据库、LangChain 等知识点',
    '规划学习路径：7 个章节，预计 12 小时完成',
    '已生成完整课程内容，包含课件、实操指南和测试题',
    '已设计 4 个实操任务和 3 组测试题',
    '审核通过：幻觉风险低，知识覆盖率 95%，难度匹配度良好',
  ]

  for (let i = 0; i < result.length; i++) {
    result[i].status = 'processing'
    await new Promise((resolve) => setTimeout(resolve, 600))
    result[i].status = 'completed'
    result[i].summary = summaries[i]
    result[i].duration = Math.floor(Math.random() * 3) + 1
    if (i < result.length - 1) {
      result[i + 1].status = 'processing'
    }
  }
  return result
}
