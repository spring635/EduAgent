/**
 * 课程详情页 Mock 数据
 * 后续替换为真实接口：
 * GET /api/v1/courses/{course_id}
 * GET /api/v1/courses/{course_id}/slides
 * GET /api/v1/courses/{course_id}/practice-guide
 * GET /api/v1/courses/{course_id}/test-items
 */

import { MOCK_COURSES, type MockCourse } from './my-courses-mock'

export type ChapterStatus = 'completed' | 'current' | 'pending'
export type SlideLayout = 'cover' | 'content' | 'summary'
export type PracticeType = 'choice' | 'short_answer' | 'project'
export type ResourceType = 'document' | 'video' | 'case' | 'external'

export interface CourseBasicInfo {
  id: number
  title: string
  domain: string
  topic: string
  difficulty: MockCourse['difficulty']
  difficultyLabel: string
  summary: string
  progress: number
  createdAt: string
  updatedAt: string
  isFavorite: boolean
  tags: string[]
}

export interface CourseChapter {
  id: string
  title: string
  summary: string
  status: ChapterStatus
  duration: string
}

export interface ChapterExample {
  title: string
  description: string
  steps: string[]
}

export interface CourseChapterContent {
  chapterId: string
  title: string
  learningObjectives: string[]
  paragraphs: string[]
  keyPoints: string[]
  example: ChapterExample
}

export interface CourseSlide {
  id: string
  title: string
  subtitle?: string
  layout: SlideLayout
  points: string[]
  note?: string
}

export interface PracticeOption {
  label: string
  value: string
}

export interface PracticeTask {
  id: string
  type: PracticeType
  title: string
  description: string
  options?: PracticeOption[]
  placeholder?: string
  deliverables?: string[]
}

export interface RecommendedResource {
  id: string
  type: ResourceType
  title: string
  description: string
  url: string
}

export interface MockCourseDetail {
  basicInfo: CourseBasicInfo
  chapters: CourseChapter[]
  chapterContents: CourseChapterContent[]
  slides: CourseSlide[]
  practices: PracticeTask[]
  resources: RecommendedResource[]
}

const baseChapters: CourseChapter[] = [
  {
    id: 'rag-overview',
    title: '第一章：RAG 是什么',
    summary: '理解检索增强生成的基本概念、适用场景和整体流程。',
    status: 'completed',
    duration: '35 分钟',
  },
  {
    id: 'document-processing',
    title: '第二章：文档处理与切分',
    summary: '学习如何清洗文档、切分段落，并为后续检索准备知识片段。',
    status: 'completed',
    duration: '45 分钟',
  },
  {
    id: 'embedding',
    title: '第三章：Embedding 与向量化',
    summary: '掌握文本向量化的作用，理解向量相似度和检索召回。',
    status: 'current',
    duration: '50 分钟',
  },
  {
    id: 'vector-db',
    title: '第四章：向量数据库实战',
    summary: '使用 ChromaDB 保存向量，并完成基础查询和 Top-K 检索。',
    status: 'pending',
    duration: '60 分钟',
  },
  {
    id: 'retrieval-generation',
    title: '第五章：检索与生成链路',
    summary: '把检索结果组装进提示词，调用大模型生成可信回答。',
    status: 'pending',
    duration: '55 分钟',
  },
  {
    id: 'evaluation',
    title: '第六章：效果评估与优化',
    summary: '从召回质量、回答准确性和响应速度三个维度优化系统。',
    status: 'pending',
    duration: '40 分钟',
  },
  {
    id: 'project',
    title: '第七章：项目复盘与进阶',
    summary: '完成知识库问答 Demo，并整理可继续扩展的工程方向。',
    status: 'pending',
    duration: '45 分钟',
  },
]

const baseChapterContents: CourseChapterContent[] = [
  {
    chapterId: 'rag-overview',
    title: 'RAG 基础概念与应用场景',
    learningObjectives: [
      '说清楚 RAG 为什么需要“检索 + 生成”组合',
      '识别适合使用 RAG 的知识密集型场景',
      '理解用户问题、知识库、检索器和大模型之间的关系',
    ],
    paragraphs: [
      'RAG（Retrieval-Augmented Generation）通过先检索可信知识片段，再让大模型基于片段生成回答，减少模型凭空编造的概率。',
      '在企业知识库、课程答疑、文档助手等场景中，RAG 可以把已有资料转化为可问答、可追溯的知识服务。',
    ],
    keyPoints: ['检索增强生成', '知识库依据', '上下文组装', '可信回答'],
    example: {
      title: '课程资料问答助手',
      description: '用户提问“RAG 系统为什么需要向量数据库？”系统先召回课程资料中的相关片段，再组织回答。',
      steps: ['接收用户问题', '检索相关知识片段', '把片段写入提示词', '生成带依据的回答'],
    },
  },
  {
    chapterId: 'document-processing',
    title: '文档清洗、切分与知识片段准备',
    learningObjectives: [
      '理解文档切分对检索质量的影响',
      '选择适合课程资料的 chunk size 和 overlap',
      '为每个知识片段保留标题、来源和标签信息',
    ],
    paragraphs: [
      '文档切分不是简单按字数截断，而是要尽量保留语义完整性。过短会缺少上下文，过长会影响召回精度。',
      '课程资料通常适合按章节、标题和段落进行分层切分，并在每个片段上记录来源，方便后续展示引用依据。',
    ],
    keyPoints: ['语义切分', 'Chunk Size', 'Overlap', '来源追踪'],
    example: {
      title: '把课程讲义切成可检索片段',
      description: '将“向量数据库”章节按小标题拆成多个片段，每个片段保留章节名和知识点标签。',
      steps: ['读取原始文档', '按标题分段', '合并过短片段', '补充来源和知识点标签'],
    },
  },
  {
    chapterId: 'embedding',
    title: 'Embedding 与文本向量化',
    learningObjectives: [
      '理解文本向量如何表达语义相似度',
      '区分关键词检索和向量检索的使用边界',
      '能解释 Top-K 召回结果为什么需要人工评估',
    ],
    paragraphs: [
      'Embedding 模型会把文本转换成高维向量。语义越接近的文本，向量距离通常越近，因此系统可以通过相似度找到与问题相关的知识片段。',
      '向量检索适合处理同义表达和自然语言问题，但它不是绝对准确的。真实项目中需要结合召回样例、人工抽检和问题集评估进行优化。',
    ],
    keyPoints: ['Embedding 模型', '向量相似度', 'Top-K 召回', '检索评估'],
    example: {
      title: '检索“如何降低幻觉风险”',
      description: '问题被向量化后，与知识库片段进行相似度计算，召回“引用依据”“检索增强生成”等相关片段。',
      steps: ['问题向量化', '计算相似度', '返回 Top-K 片段', '检查片段是否真正相关'],
    },
  },
  {
    chapterId: 'vector-db',
    title: '向量数据库存储与查询',
    learningObjectives: [
      '理解向量数据库在 RAG 系统中的职责',
      '掌握集合、元数据和查询结果的基本概念',
      '能完成一次从写入到查询的最小闭环',
    ],
    paragraphs: [
      '向量数据库负责保存文本片段、向量表示和元数据。相比普通数据库，它更擅长根据语义相似度进行近邻搜索。',
      '在课程 Demo 中，可以先使用 ChromaDB 这样的轻量工具完成验证，再根据规模和性能需求选择更适合的生产方案。',
    ],
    keyPoints: ['ChromaDB', 'Metadata', 'Collection', '近邻搜索'],
    example: {
      title: '保存课程片段并查询',
      description: '把切分后的课程片段写入 collection，用户提问后查询最相近的 3 个片段。',
      steps: ['创建 collection', '写入文本和向量', '附加来源元数据', '按 query 返回结果'],
    },
  },
  {
    chapterId: 'retrieval-generation',
    title: '检索结果组装与回答生成',
    learningObjectives: [
      '把检索片段组织成清晰的提示词上下文',
      '约束模型只基于已提供依据回答',
      '为回答保留引用来源，便于用户判断可信度',
    ],
    paragraphs: [
      'RAG 的生成阶段需要把检索片段、用户问题和回答要求组合成提示词。提示词越清晰，模型越容易生成可追溯的答案。',
      '如果检索片段不足，应让系统承认资料不足，而不是强行生成看似完整的回答。',
    ],
    keyPoints: ['上下文窗口', '提示词约束', '引用依据', '资料不足处理'],
    example: {
      title: '生成带引用的课程答疑',
      description: '系统根据召回片段回答“Embedding 有什么作用”，并展示来自哪一章课程资料。',
      steps: ['筛选相关片段', '构造提示词', '生成回答', '展示引用依据'],
    },
  },
  {
    chapterId: 'evaluation',
    title: 'RAG 效果评估与优化',
    learningObjectives: [
      '使用问题集评估检索召回质量',
      '区分检索失败和生成失败',
      '提出可落地的优化动作',
    ],
    paragraphs: [
      'RAG 系统优化要先定位问题来源：是没有检索到相关片段，还是片段正确但回答生成不准确。',
      '常见优化方式包括调整切分粒度、补充知识库、修改召回数量、加入重排序和优化提示词。',
    ],
    keyPoints: ['召回率', '重排序', '问题集评估', '提示词优化'],
    example: {
      title: '排查一次错误回答',
      description: '当系统没有回答出“向量数据库的作用”，先查看召回片段，再决定调整切分还是补充资料。',
      steps: ['复现问题', '检查召回片段', '判断失败类型', '执行优化并复测'],
    },
  },
  {
    chapterId: 'project',
    title: '知识库问答 Demo 项目复盘',
    learningObjectives: [
      '梳理完整 RAG Demo 的模块边界',
      '检查项目是否达到课程验收标准',
      '规划后续部署、权限和监控能力',
    ],
    paragraphs: [
      '完成 Demo 后，需要从工程视角复盘数据处理、索引构建、问答链路、前端交互和异常处理。',
      '一个可展示的课程项目不只要能跑通，还要能说明资料来源、失败边界和下一步优化方向。',
    ],
    keyPoints: ['项目闭环', '验收标准', '异常处理', '进阶扩展'],
    example: {
      title: '提交课程结课项目',
      description: '提交一个可以导入课程文档、提问并返回引用依据的最小知识库问答系统。',
      steps: ['整理项目结构', '录入示例资料', '完成问答演示', '写出复盘说明'],
    },
  },
]

const baseSlides: CourseSlide[] = [
  {
    id: 'slide-cover',
    title: 'RAG 应用开发入门到实战',
    subtitle: '从课程资料到知识库问答 Demo',
    layout: 'cover',
    points: ['课程目标', '核心链路', '项目实战'],
    note: '当前为 HTML/CSS 模拟幻灯片，不生成真实 PPT 文件。',
  },
  {
    id: 'slide-flow',
    title: 'RAG 核心流程',
    layout: 'content',
    points: ['用户问题进入系统', '检索器从知识库召回相关片段', '大模型基于片段生成回答', '前端展示回答和引用依据'],
    note: '先检索，再生成，是降低幻觉风险的关键设计。',
  },
  {
    id: 'slide-embedding',
    title: 'Embedding 的作用',
    layout: 'content',
    points: ['把文本转换为可计算的向量', '用相似度寻找相关知识片段', '支持同义表达和自然语言问题', '需要通过问题集持续评估召回质量'],
  },
  {
    id: 'slide-project',
    title: '项目实践任务',
    layout: 'content',
    points: ['准备一份课程文档', '完成文档切分和向量化', '接入向量数据库检索', '实现问答页面并展示引用依据'],
  },
  {
    id: 'slide-summary',
    title: '本节总结',
    subtitle: '把知识库、检索和生成连成可验证闭环',
    layout: 'summary',
    points: ['RAG 适合知识密集型问答', '切分与召回决定回答质量上限', '项目验收要关注可追溯和可复现'],
  },
]

const basePractices: PracticeTask[] = [
  {
    id: 'practice-choice',
    type: 'choice',
    title: '选择题：RAG 为什么需要检索环节？',
    description: '选择最符合课程内容的一项。',
    options: [
      { label: '降低模型幻觉，并让回答基于知识库依据', value: 'a' },
      { label: '替代前端页面渲染逻辑', value: 'b' },
      { label: '压缩图片和视频资源', value: 'c' },
      { label: '直接跳过大模型生成步骤', value: 'd' },
    ],
  },
  {
    id: 'practice-short',
    type: 'short_answer',
    title: '简答题：如何判断检索失败？',
    description: '请用 2-3 句话说明你会查看哪些结果来定位问题。',
    placeholder: '例如：先检查 Top-K 片段是否覆盖问题所需知识，再判断是否需要调整切分粒度...',
  },
  {
    id: 'practice-project',
    type: 'project',
    title: '项目实践：完成一个最小 RAG Demo',
    description: '基于一份课程文档，实现可提问、可检索、可展示引用依据的 Demo。',
    deliverables: [
      '文档切分脚本或处理说明',
      '向量数据库写入与查询示例',
      '问答页面截图或演示记录',
      '一次失败案例与优化建议',
    ],
  },
]

const baseResources: RecommendedResource[] = [
  {
    id: 'res-doc-1',
    type: 'document',
    title: 'RAG 应用开发基础教程',
    description: '覆盖 RAG 流程、文档切分、Embedding 与检索增强生成基础。',
    url: '#',
  },
  {
    id: 'res-video-1',
    type: 'video',
    title: '向量数据库快速入门视频',
    description: '用可视化案例解释向量相似度、Top-K 检索和索引查询。',
    url: '#',
  },
  {
    id: 'res-case-1',
    type: 'case',
    title: '知识库问答系统项目案例',
    description: '展示从资料导入、检索召回到前端问答展示的完整项目结构。',
    url: '#',
  },
  {
    id: 'res-link-1',
    type: 'external',
    title: 'LangChain RAG Guide',
    description: '外部链接占位，真实接入后可跳转到官方或课程指定资料。',
    url: '#',
  },
]

function toBasicInfo(course: MockCourse): CourseBasicInfo {
  return {
    id: course.id,
    title: course.title,
    domain: course.domain,
    topic: course.topic,
    difficulty: course.difficulty,
    difficultyLabel: course.difficultyLabel,
    summary: course.summary,
    progress: course.progress,
    createdAt: course.createdAt,
    updatedAt: course.updatedAt,
    isFavorite: course.isFavorite,
    tags: course.tags,
  }
}

function createDetail(course: MockCourse): MockCourseDetail {
  return {
    basicInfo: toBasicInfo(course),
    chapters: baseChapters,
    chapterContents: baseChapterContents,
    slides: baseSlides,
    practices: basePractices,
    resources: baseResources,
  }
}

export const MOCK_COURSE_DETAILS: Record<number, MockCourseDetail> = MOCK_COURSES.reduce(
  (details, course) => {
    details[course.id] = createDetail(course)
    return details
  },
  {} as Record<number, MockCourseDetail>,
)

export function getCourseDetail(courseId: number): MockCourseDetail | null {
  return MOCK_COURSE_DETAILS[courseId] ?? null
}
