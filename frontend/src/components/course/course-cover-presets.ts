import type { Component } from 'vue'
import {
  Box,
  ChatDotRound,
  Coin,
  Compass,
  Connection,
  DataAnalysis,
  Document,
  MagicStick,
  Reading,
  Share,
} from '@element-plus/icons-vue'

export interface CourseCoverPreset {
  icon: Component
  background: string
  shadow: string
  /** 组合好的内联样式，模板可直接 :style="preset.style" */
  style: { background: string; boxShadow: string }
}

function defineCover(icon: Component, stops: [string, string, string], shadowColor: string): CourseCoverPreset {
  const background = `linear-gradient(155deg, ${stops[0]} 0%, ${stops[1]} 58%, ${stops[2]} 100%)`
  return {
    icon,
    background,
    shadow: shadowColor,
    style: { background, boxShadow: `0 12px 24px ${shadowColor}` },
  }
}

/** 默认封面：未匹配到主题键时回退到书籍图标。 */
export const DEFAULT_COVER: CourseCoverPreset = defineCover(
  Reading,
  ['#0754fe', '#397bff', '#8db1ff'],
  'rgba(7, 84, 254, 0.18)',
)

/**
 * 封面主题预设：按课程主题匹配图标与渐变配色。
 * 渐变统一为 155deg 三段式（深→浅），shadow 取首段色加透明度。
 */
const COVER_PRESETS = {
  'rag-chat': defineCover(ChatDotRound, ['#0754fe', '#397bff', '#8db1ff'], 'rgba(7, 84, 254, 0.18)'),
  'vector-db': defineCover(DataAnalysis, ['#6d28d9', '#8b5cf6', '#c4b5fd'], 'rgba(109, 40, 217, 0.18)'),
  python: defineCover(Compass, ['#d97706', '#f59e0b', '#fcd34d'], 'rgba(217, 119, 6, 0.18)'),
  graph: defineCover(Share, ['#4f46e5', '#6366f1', '#a5b4fc'], 'rgba(79, 70, 229, 0.18)'),
  api: defineCover(Connection, ['#0d9488', '#14b8a6', '#5eead4'], 'rgba(13, 148, 136, 0.18)'),
  prompt: defineCover(MagicStick, ['#db2777', '#ec4899', '#f9a8d4'], 'rgba(219, 39, 119, 0.18)'),
  docker: defineCover(Box, ['#0284c7', '#0ea5e9', '#7dd3fc'], 'rgba(2, 132, 199, 0.18)'),
  sql: defineCover(Coin, ['#0e7490', '#06b6d4', '#67e8f9'], 'rgba(14, 116, 144, 0.18)'),
  'doc-chat': defineCover(Document, ['#be123c', '#e11d48', '#fda4af'], 'rgba(190, 18, 60, 0.18)'),
} satisfies Record<string, CourseCoverPreset>

export type CourseIconKey = keyof typeof COVER_PRESETS

const COVER_PRESET_LOOKUP = COVER_PRESETS as Record<string, CourseCoverPreset | undefined>

/** 按主题键取封面预设，未知键回退默认封面。 */
export function resolveCourseCover(icon?: string): CourseCoverPreset {
  return (icon ? COVER_PRESET_LOOKUP[icon] : undefined) ?? DEFAULT_COVER
}

/** 图标解析可用的课程元数据；与 MyCourseListItem 的子集兼容。 */
export interface CourseIconSource {
  title?: string
  domain?: string
  topic?: string
  tags?: readonly string[]
}

/**
 * 主题关键词规则：按数组顺序匹配，命中即返回。
 * 顺序即优先级——具体主题（向量/SQL）必须先于泛化主题（RAG/文档），
 * 避免「向量数据库」被 sql 规则截胡。
 */
const ICON_KEYWORD_RULES: ReadonlyArray<{ key: CourseIconKey; keywords: string[] }> = [
  { key: 'vector-db', keywords: ['向量', 'embedding', '嵌入', 'bge', 'milvus', 'faiss', '语义检索'] },
  { key: 'sql', keywords: ['sql', 'mysql', 'postgresql', 'postgres', 'sqlite', '关系型', '建表'] },
  { key: 'api', keywords: ['fastapi', 'api', '接口', '后端', 'rest', 'flask', 'django', '服务端', '微服务'] },
  { key: 'python', keywords: ['python', '编程', '代码', '爬虫', '脚本', '语法'] },
  { key: 'graph', keywords: ['agent', '智能体', 'langgraph', 'langchain', '编排', '工作流', '多智能体', 'react'] },
  { key: 'prompt', keywords: ['提示词', 'prompt', '大模型应用'] },
  { key: 'docker', keywords: ['docker', '容器', '部署', 'kubernetes', 'k8s', 'linux', '运维', 'devops'] },
  { key: 'doc-chat', keywords: ['文档', 'pdf', '讲义', '笔记', '报告'] },
  { key: 'rag-chat', keywords: ['rag', '检索增强', '问答', '对话', '知识库', 'chatbot', '聊天机器人'] },
]

/**
 * 按课程元数据解析封面主题键：标题、领域、主题、标签拼接后做关键词匹配，
 * 全部未命中返回 null（由 resolveCourseCoverFor 回退默认封面）。
 * 不使用 summary 参与匹配：自由文本容易误触发关键词。
 */
export function resolveCourseIconKey(course: CourseIconSource): CourseIconKey | null {
  const haystack = [course.title, course.domain, course.topic, ...(course.tags ?? [])]
    .filter((value): value is string => Boolean(value))
    .join(' ')
    .toLocaleLowerCase()

  if (!haystack) return null
  for (const rule of ICON_KEYWORD_RULES) {
    if (rule.keywords.some((keyword) => haystack.includes(keyword))) return rule.key
  }
  return null
}

/** 一步到位：由课程元数据直接得到封面预设。 */
export function resolveCourseCoverFor(course: CourseIconSource): CourseCoverPreset {
  const key = resolveCourseIconKey(course)
  return key ? COVER_PRESET_LOOKUP[key] ?? DEFAULT_COVER : DEFAULT_COVER
}
