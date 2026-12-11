export interface PopularCourseFixture {
  id: string
  title: string
  description: string
  /** 课程在外部学习站点的真实地址，卡片点击后新标签页打开 */
  href: string
  /** 课程来源站点名，如「哔哩哔哩」「菜鸟教程」 */
  source: string
  /** 封面主题键，决定卡片的图标与配色，见 PopularCourseCard 的 COVER_PRESETS */
  icon: string
  /** 累计观看数 */
  viewCount: number
  /** 累计收藏数 */
  favoriteCount: number
}

/**
 * 9 门热门课程的固定数据，均指向哔哩哔哩、菜鸟教程等外部学习站点的
 * 真实课程页；标题与简介已与链接目标的实际课程内容对齐。
 * 视图层纯展示使用，不联动后端、不与个人收藏互通。
 */
const COURSE_LIBRARY: Array<Omit<PopularCourseFixture, 'id'>> = [
  {
    title: 'RAG 从入门到实战：搭建可落地的问答系统',
    description: '5 小时从 0 到 1 系统拆解 RAG 全流程：核心概念、嵌入向量、向量数据库到 LangChain 实战与评估。',
    href: 'https://www.bilibili.com/video/BV1ByVg6FE9q/',
    source: '哔哩哔哩',
    icon: 'rag-chat',
    viewCount: 18234,
    favoriteCount: 412,
  },
  {
    title: '大模型 RAG 系统课：嵌入模型与向量数据库',
    description: '76 集系统讲解 embedding 选型、向量数据库部署、文档分块与 Ragas 评估，附企业级实战项目。',
    href: 'https://www.bilibili.com/video/BV1p1TezKEXA/',
    source: '哔哩哔哩',
    icon: 'vector-db',
    viewCount: 9876,
    favoriteCount: 287,
  },
  {
    title: 'Python3 入门教程',
    description: '菜鸟教程经典 Python3 系统课程：从基础语法、数据结构到面向对象，支持在线实例运行。',
    href: 'https://www.runoob.com/python3/python3-tutorial.html',
    source: '菜鸟教程',
    icon: 'python',
    viewCount: 7341,
    favoriteCount: 198,
  },
  {
    title: 'LangGraph 从入门到精通：AI Agent 实战开发',
    description: '手把手带你用 LangGraph 构建 AI Agent：从核心概念、状态编排到多智能体协作实战。',
    href: 'https://www.bilibili.com/video/BV1SCLq6aEr9/',
    source: '哔哩哔哩',
    icon: 'graph',
    viewCount: 12560,
    favoriteCount: 365,
  },
  {
    title: 'FastAPI 完整教程：初级到高级',
    description: '从 RESTful API 开发到 JWT 认证、数据库集成与应用部署，逐行代码带你实战。',
    href: 'https://www.bilibili.com/video/BV1jS421d7bL/',
    source: '哔哩哔哩',
    icon: 'api',
    viewCount: 6123,
    favoriteCount: 156,
  },
  {
    title: '吴恩达《面向开发者的 ChatGPT 提示工程》',
    description: 'OpenAI 与 DeepLearning.AI 官方课程中英字幕版：两大提示原则、系统化设计与聊天机器人构建。',
    href: 'https://www.bilibili.com/video/BV1e8411o7NP/',
    source: '哔哩哔哩',
    icon: 'prompt',
    viewCount: 21432,
    favoriteCount: 521,
  },
  {
    title: 'Docker 入门教程',
    description: '菜鸟教程 Docker 系统课程：镜像、容器、网络与 Compose 编排，从安装到部署全流程。',
    href: 'https://www.runoob.com/docker/docker-tutorial.html',
    source: '菜鸟教程',
    icon: 'docker',
    viewCount: 4287,
    favoriteCount: 102,
  },
  {
    title: 'SQL 入门教程',
    description: '菜鸟教程 SQL 系统课程：查询、连接、索引与事务，每章附在线实例随手演练。',
    href: 'https://www.runoob.com/sql/sql-tutorial.html',
    source: '菜鸟教程',
    icon: 'sql',
    viewCount: 8901,
    favoriteCount: 234,
  },
  {
    title: 'RAG 实战指南：构建你的文档对话系统',
    description: '1.5 小时精讲 RAG 系统的关键组件与常见误区：从数据处理、向量检索到混合检索优化。',
    href: 'https://www.bilibili.com/video/BV1P1nCzPEU9/',
    source: '哔哩哔哩',
    icon: 'doc-chat',
    viewCount: 15678,
    favoriteCount: 389,
  },
]

/**
 * 卡片渲染接受的数据形态：热门课程页使用完整 fixture；
 * 首页个性化课程只带 id/title/description（无外链、无计数）。
 */
export type PopularCourseCardModel = Omit<
  PopularCourseFixture,
  'href' | 'source' | 'icon' | 'viewCount' | 'favoriteCount'
> & Partial<Pick<PopularCourseFixture, 'href' | 'source' | 'icon' | 'viewCount' | 'favoriteCount'>>

/**
 * 生成热门课程列表（默认 9 张）。
 * 当 count 超出 LIBRARY 长度时复用最后一条数据。
 */
export function createPopularCourseFixtures(count: number): PopularCourseFixture[] {
  return Array.from({ length: count }, (_, index) => {
    const course = COURSE_LIBRARY[index] ?? COURSE_LIBRARY[COURSE_LIBRARY.length - 1]
    return {
      id: `mock-popular-course-${index + 1}`,
      ...course,
    }
  })
}
