import { createMockGenerationSource } from '@/api/mock-adapter/mock-generation-source'
import type {
  CourseDetailView,
  CourseLearningPathResult,
  CoursePackage,
  CourseSlidesResult,
  CourseTestItem,
  PracticeGuide,
} from '@/api/course'
import type { ProfileResult } from '@/types/profile'
import type { TestSubmissionResult } from '@/api/learning'

export const courseDetailVisualFixture: CourseDetailView = {
  basicInfo: {
    id: 9001,
    title: 'RAG后端开发实战',
    domain: 'RAG',
    topic: 'RAG工程开发',
    difficulty: 'intermediate',
    difficultyLabel: '进阶',
    summary: '面向具备Python或后端基础的学习者',
    progress: 37.5,
    createdAt: '2026-08-10',
    updatedAt: '2026-08-10',
    isFavorite: false,
    tags: ['文档处理', 'Embedding', '向量检索', 'Prompt构建', 'RAG API', '效果评估'],
    courseVariant: 'formal',
    canStartLearning: true,
    qualityStatus: 'passed',
  },
  chapters: [
    { id: 'chapter-1', title: 'RAG系统全景', summary: '', status: 'completed', duration: '' },
    { id: 'chapter-2', title: '文档加载与文本分块', summary: '', status: 'completed', duration: '' },
    { id: 'chapter-3', title: 'Embedding与向量检索', summary: '', status: 'current', duration: '' },
    { id: 'chapter-4', title: '检索策略优化', summary: '', status: 'pending', duration: '' },
    { id: 'chapter-5', title: 'Prompt与上下文构建', summary: '', status: 'pending', duration: '' },
    { id: 'chapter-6', title: 'RAG API开发', summary: '', status: 'pending', duration: '' },
    { id: 'chapter-7', title: '引用与效果评估', summary: '', status: 'pending', duration: '' },
    { id: 'chapter-8', title: '综合项目', summary: '', status: 'pending', duration: '' },
  ],
  chapterContents: [
    {
      chapterId: 'chapter-3',
      title: 'Embedding与向量检索',
      learningObjectives: ['通过系统学习 RAG 的核心技术与工程实践，掌握构建高质量知识应用的完整能力。'],
      paragraphs: [],
      keyPoints: ['Embedding', '向量检索'],
      example: { title: '', description: '', steps: [] },
    },
  ],
  slides: [
    { id: 'slide-1', title: 'RAG系统全景', layout: 'content', points: [] },
    { id: 'slide-2', title: '文档加载与文本分块', layout: 'content', points: [] },
    { id: 'slide-3', title: 'Embedding与向量检索', layout: 'content', points: [] },
  ],
  practices: [
    { id: 'practice-guide', type: 'project', title: '构建基础向量检索流程', description: '完成最小可用的向量检索流程。' },
  ],
  resources: [
    { id: 'resource-1', type: 'document', title: 'RAG工程实践参考', description: '课程配套参考资料', url: '#' },
  ],
  review: {
    reviewStatus: 'passed',
    riskLevel: 'low',
    summary: '课程结构、知识覆盖与学习目标一致。',
    issues: [],
    revisionSuggestions: [],
    qualityStatus: 'passed',
  },
  generationSource: createMockGenerationSource(),
  courseStructureTags: [],
  multiAgentTaskId: null,
}

export const coursePathVisualFixture: {
  coursePackage: CoursePackage
  learningPath: CourseLearningPathResult
  profile: ProfileResult
} = {
  coursePackage: {
    course_id: 9001,
    title: 'RAG后端开发实战',
    domain: 'RAG',
    topic: 'RAG工程开发',
    difficulty: 'intermediate',
    summary: '面向具备Python或后端基础的学习者',
    status: 'published',
    review_status: 'passed',
    course_variant: 'formal',
    can_start_learning: true,
    resources: {
      slides_count: 18,
      has_practice_guide: true,
      test_items_count: 10,
      has_learning_path: true,
      has_review_report: true,
    },
    generation_source: createMockGenerationSource(),
    view: {
      basicInfo: {
        id: 9001,
        title: 'RAG后端开发实战',
        domain: 'RAG',
        topic: 'RAG工程开发',
        difficulty: 'intermediate',
        difficultyLabel: '进阶',
        summary: '面向具备Python或后端基础的学习者',
        progress: 50,
        createdAt: '2026-08-10',
        updatedAt: '2026-08-10',
        isFavorite: false,
        tags: ['RAG基础', '文档处理', '向量检索', '工程实践'],
        courseVariant: 'formal',
        canStartLearning: true,
        qualityStatus: 'passed',
      },
      chapters: [
        { id: 'chapter-1', title: 'RAG基础概念', summary: '', status: 'completed', duration: '', moduleTitle: '建立基础', keyPoints: ['RAG基础'] },
        { id: 'chapter-2', title: '文档处理与分块', summary: '', status: 'completed', duration: '', moduleTitle: '建立基础', keyPoints: ['文档处理'] },
        { id: 'chapter-3', title: 'Embedding与向量检索', summary: '', status: 'completed', duration: '', moduleTitle: '核心技术', keyPoints: ['Embedding'] },
        { id: 'chapter-4', title: '检索增强与生成', summary: '', status: 'completed', duration: '', moduleTitle: '核心技术', keyPoints: ['检索增强'] },
        { id: 'chapter-5', title: 'Prompt工程与优化', summary: '', status: 'current', duration: '', moduleTitle: '核心技术', keyPoints: ['Prompt优化'] },
        { id: 'chapter-6', title: '构建RAG后端服务', summary: '', status: 'pending', duration: '', moduleTitle: '工程实践', keyPoints: ['RAG API'] },
        { id: 'chapter-7', title: '性能优化与评估', summary: '', status: 'pending', duration: '', moduleTitle: '工程实践', keyPoints: ['效果评估'] },
        { id: 'chapter-8', title: 'RAG项目实战', summary: '', status: 'pending', duration: '', moduleTitle: '综合项目', keyPoints: ['项目交付'] },
      ],
    },
  },
  learningPath: {
    path_nodes: [
      { order: 1, title: 'RAG基础概念', status: 'completed' },
      { order: 2, title: '文档处理与分块', status: 'completed' },
      { order: 3, title: 'Embedding与向量检索', status: 'completed' },
      { order: 4, title: '检索增强与生成', status: 'completed' },
      { order: 5, title: 'Prompt工程与优化', status: 'current' },
      { order: 6, title: '构建RAG后端服务', status: 'pending' },
      { order: 7, title: '性能优化与评估', status: 'pending' },
      { order: 8, title: 'RAG项目实战', status: 'pending' },
    ],
    next_recommendation: '完成 Prompt 工程与优化后，再进入后端服务开发。',
    generation_source: createMockGenerationSource(),
  },
  profile: {
    goal_summary: '构建可部署的 RAG 后端服务',
    ability_profile: {
      strong_points: ['Python后端开发'],
      weak_points: ['检索效果评估'],
      ability_scores: [],
    },
    preference_tags: [],
    learning_path: [],
    improvement_suggestions: [],
    recommended_courses: [],
    updated_at: '2026-08-10',
  },
}

const slideFixtureTitles = [
  'RAG 的定义与核心思想',
  '文档加载与预处理',
  'Embedding模型选择',
  '向量表示与语义空间',
  '文本切分策略',
  '向量数据库基础',
  '索引构建与检索',
  '相似度计算方法',
  '召回结果排序',
  '上下文窗口组织',
  'Prompt 模板设计',
  '引用来源展示',
  '检索质量评估',
  '回答质量评估',
  '异常与降级处理',
  '服务接口设计',
  '部署与运行监控',
  '综合项目回顾',
]

const embeddingSlideHtml = `
  <section class="lesson-slide">
    <div class="lesson-slide__eyebrow"><span>03</span><strong>Embedding模型选择</strong></div>
    <h1>Embedding 与向量检索</h1>
    <p class="lesson-slide__lead">将文本转化为向量，在向量空间中进行高效、精准的语义检索</p>
    <div class="lesson-slide__columns">
      <div class="lesson-slide__concepts">
        <section>
          <h2>什么是 Embedding?</h2>
          <p>Embedding 是将文本、句子或文档转换为高维向量的过程，使语义相似的内容在向量空间中距离更近。</p>
        </section>
        <section>
          <h2>向量检索的优势</h2>
          <ul><li>捕捉关键词之外的语义关系</li><li>对表达方式的变化更不敏感</li><li>支持大规模数据的高效检索</li></ul>
        </section>
        <section>
          <h2>典型应用</h2>
          <p>语义搜索、问答系统、推荐系统和知识库检索等 RAG 核心场景。</p>
        </section>
      </div>
      <section class="lesson-slide__comparison">
        <h2>关键词检索 vs 向量检索</h2>
        <table>
          <thead><tr><th>关键词检索</th><th>向量检索</th></tr></thead>
          <tbody>
            <tr><td>基于词匹配</td><td>基于语义相似度</td></tr>
            <tr><td>返回关键词匹配结果</td><td>返回语义最相关结果</td></tr>
            <tr><td>表达变化较敏感</td><td>理解不同表达的相近含义</td></tr>
          </tbody>
        </table>
      </section>
    </div>
    <blockquote><strong>核心思想：</strong>让计算机理解语义，而不仅仅是匹配字符。</blockquote>
  </section>
`

export const courseSlidesVisualFixture: {
  coursePackage: CoursePackage
  slidesResult: CourseSlidesResult
} = {
  coursePackage: coursePathVisualFixture.coursePackage,
  slidesResult: {
    course_id: 9001,
    current_slide_no: 3,
    progress: 16.7,
    slides: slideFixtureTitles.map((title, index) => {
      const slideNo = index + 1
      const chapterOrder = slideNo === 1 ? 1 : slideNo === 2 ? 2 : slideNo <= 8 ? 3 : 4
      return {
        slide_no: slideNo,
        title,
        content_html: slideNo === 3
          ? embeddingSlideHtml
          : `<section><h1>${title}</h1><p>本页内容来自当前课程课件。</p></section>`,
        layout_type: slideNo === 1 ? 'cover' : 'content',
        used_chunk_ids: [`chapter-order:${chapterOrder}`],
      }
    }),
  },
}

export const coursePracticeVisualFixture: {
  coursePackage: CoursePackage
  guide: PracticeGuide
} = {
  coursePackage: coursePathVisualFixture.coursePackage,
  guide: {
    practice_guide_id: 9001,
    title: '构建一个基础向量检索流程',
    objective: '使用向量模型与向量数据库，构建一个最小可用的向量检索流程。给定用户查询，能够从已构建的向量索引中检索出最相关的文档内容，并返回结果。',
    prerequisites: ['准备课程提供的文档文件', '可运行的 Python 环境', '选定的向量数据库'],
    steps: [
      '读取提供的文档文件，对文本进行切分。',
      '使用指定的 Embedding 模型将文本片段转换为向量。',
      '将向量及对应元数据写入向量数据库。',
      '实现查询接口：输入用户问题，返回 Top-K 最相关的文档片段及相似度分数。',
    ],
    acceptance_criteria: [
      '提交可运行的检索流程结果与必要说明。',
      '展示查询问题及 Top-K 检索结果，并说明关键检索参数。',
    ],
    common_errors: [
      'Embedding 输出维度与索引配置不一致。',
      '未保留可识别检索来源的元数据。',
    ],
  },
}

const courseTestFixtureItems: CourseTestItem[] = [
  {
    id: 9101,
    question_type: 'single_choice',
    question: 'Embedding 模型的主要作用是什么？',
    options: ['把文本转换为向量表示', '直接生成数据库表', '压缩课程课件', '替代所有检索流程'],
    difficulty: 'easy',
    score: 10,
  },
  {
    id: 9102,
    question_type: 'single_choice',
    question: '向量数据库在 RAG 流程中的核心职责是什么？',
    options: ['存储并检索向量', '生成用户密码', '渲染课程页面', '管理浏览器缓存'],
    difficulty: 'intermediate',
    score: 10,
  },
  {
    id: 9103,
    question_type: 'single_choice',
    question: '关于向量检索，下列描述正确的是？',
    options: [
      '向量检索只能基于关键词完全匹配返回结果',
      '向量检索通过比较语义相似度找到更相关的内容',
      '向量检索不需要向量化文本就能直接计算相似度',
      '向量检索只适用于图片，不能用于文本知识库',
    ],
    difficulty: 'intermediate',
    score: 10,
  },
  {
    id: 9104,
    question_type: 'single_choice',
    question: 'Top-K 参数通常表示什么？',
    options: ['返回最相关结果的数量', '模型训练轮次', '向量维度', '文档总数'],
    difficulty: 'easy',
    score: 10,
  },
  {
    id: 9105,
    question_type: 'single_choice',
    question: '余弦相似度主要衡量什么？',
    options: ['两个向量方向的接近程度', '文件大小差异', '文本长度', '数据库响应时间'],
    difficulty: 'intermediate',
    score: 10,
  },
  {
    id: 9106,
    question_type: 'single_choice',
    question: '文档切分对检索质量的主要影响是什么？',
    options: ['影响语义粒度与上下文完整性', '决定用户权限', '改变模型供应商', '替代效果评估'],
    difficulty: 'intermediate',
    score: 10,
  },
  {
    id: 9107,
    question_type: 'single_choice',
    question: '检索结果重排的目标是什么？',
    options: ['提升结果相关性排序', '减少用户数量', '删除知识来源', '固定回答模板'],
    difficulty: 'intermediate',
    score: 10,
  },
  {
    id: 9108,
    question_type: 'single_choice',
    question: '评估向量检索时应关注哪类指标？',
    options: ['召回率与精确率', '页面背景色', '账号长度', '按钮圆角'],
    difficulty: 'intermediate',
    score: 10,
  },
  {
    id: 9109,
    question_type: 'single_choice',
    question: '保留检索来源信息有什么价值？',
    options: ['支持引用追溯与结果审核', '提高屏幕亮度', '隐藏课程目标', '替代用户反馈'],
    difficulty: 'easy',
    score: 10,
  },
  {
    id: 9110,
    question_type: 'short_answer',
    question: '请简述一个基础向量检索流程。',
    options: [],
    difficulty: 'advanced',
    score: 10,
  },
]

export const courseTestVisualFixture: {
  coursePackage: CoursePackage
  items: CourseTestItem[]
  initialAnswers: Record<number, string>
  currentIndex: number
  result: TestSubmissionResult
} = {
  coursePackage: coursePathVisualFixture.coursePackage,
  items: courseTestFixtureItems,
  initialAnswers: {
    9101: courseTestFixtureItems[0].options[0],
    9102: courseTestFixtureItems[1].options[0],
    9103: courseTestFixtureItems[2].options[1],
  },
  currentIndex: 2,
  result: {
    submission_id: 9901,
    score: 86,
    correct_rate: 0.86,
    weak_points: ['检索参数调整', '召回率与精确率'],
    next_recommendation: '复习检索参数与效果评估后继续学习。',
  },
}
