/**
 * Stage 9 Typed Block renderer registry（最终冻结稿：禁止猜测 text/question/note 字段）。
 *
 * 每个 block_type 一个类型化渲染函数，输入对应 body（discriminated union），
 * 输出纯文本展示行（全部由渲染层插值转义，无 v-html）。
 * quiz 的 answer_index 为 null（legacy 答案未知）时不渲染答案行，仅展示题目/选项/解析。
 */
import type {
  BlockBodyOf,
  BlockType,
  TypedContentBlock,
} from '@/api/typedBlock'

type Renderer<T extends BlockType> = (body: BlockBodyOf<T>) => string[]

const paragraph: Renderer<'paragraph'> = (body) => [body.text]
const concept: Renderer<'concept'> = (body) => [
  body.text,
  ...(body.key_terms?.length ? [`关键术语：${body.key_terms.join('、')}`] : []),
]
const example: Renderer<'example'> = (body) => [
  ...(body.title ? [`示例：${body.title}`] : []),
  body.text,
]
const steps: Renderer<'steps'> = (body) => body.steps.map((step, i) => `${i + 1}. ${step}`)
const code: Renderer<'code'> = (body) => [
  ...(body.language ? [`语言：${body.language}`] : []),
  body.code,
  ...(body.explanation ? [`说明：${body.explanation}`] : []),
]
const summary: Renderer<'summary'> = (body) => [body.text]
const quiz: Renderer<'quiz'> = (body) => {
  const lines = [
    body.question,
    ...body.options.map((opt, i) => `${String.fromCharCode(65 + i)}. ${opt}`),
  ]
  if (body.answer_index !== null && body.answer_index !== undefined) {
    lines.push(`答案：${String.fromCharCode(65 + body.answer_index)}`)
  }
  if (body.explanation) {
    lines.push(`解析：${body.explanation}`)
  }
  return lines
}
const diagram: Renderer<'diagram'> = (body) => [
  ...(body.description ? [body.description] : []),
  ...(body.caption ? [`图注：${body.caption}`] : []),
]
const conceptMap: Renderer<'concept_map'> = (body) => [
  ...(body.description ? [body.description] : []),
  ...(body.nodes?.length ? [`节点：${body.nodes.join('、')}`] : []),
  ...(body.edges?.length ? [`关系：${body.edges.join('；')}`] : []),
]
const knowledgeGap: Renderer<'knowledge_gap'> = (body) => [
  body.note,
  ...(body.missing_goals?.length ? [`缺口目标：${body.missing_goals.join('、')}`] : []),
]

export const BLOCK_RENDERERS: { [K in BlockType]: Renderer<K> } = {
  paragraph,
  concept,
  example,
  steps,
  code,
  summary,
  quiz,
  diagram,
  concept_map: conceptMap,
  knowledge_gap: knowledgeGap,
}

/**
 * A renderer model keeps code, ordered steps, and assessments semantic in the
 * Vue layer rather than flattening everything into paragraphs.
 */
export type BlockRenderModel =
  | { kind: 'lines'; lines: string[] }
  | { kind: 'steps'; steps: string[] }
  | { kind: 'code'; language: string; code: string; explanation: string | null }
  | {
    kind: 'quiz'
    question: string
    options: string[]
    answerIndex: number | null
    explanation: string | null
  }

export function getBlockRenderModel(block: TypedContentBlock): BlockRenderModel {
  switch (block.block_type) {
    case 'steps':
      return { kind: 'steps', steps: block.body.steps }
    case 'code':
      return {
        kind: 'code',
        language: block.body.language,
        code: block.body.code,
        explanation: block.body.explanation ?? null,
      }
    case 'quiz':
      return {
        kind: 'quiz',
        question: block.body.question,
        options: block.body.options,
        answerIndex: block.body.answer_index,
        explanation: block.body.explanation ?? null,
      }
    default:
      return { kind: 'lines', lines: renderBlockBody(block) }
  }
}

export function renderBlockBody(block: TypedContentBlock): string[] {
  const renderer = BLOCK_RENDERERS[block.block_type]
  if (!renderer) {
    return []
  }
  return renderer(block.body as never)
}
