<script setup lang="ts">
/**
 * EduAGent 离线课程播放器（14A 试点，纯展示、零网络、零在线校验链依赖）。
 * 数据来自后端注入的 course.export.snapshot.v1 JSON：
 * { contract_version, course_id, data_scope, content_revision_hash, scenes: [{scene, actions, blocks}] }
 * 渲染为自包含轻量视图（标题 + body 文本化 + 引用页脚 + speech 讲解）。
 */
import { computed, ref } from 'vue'

const props = defineProps<{ courseData: unknown }>()

interface BlockData {
  block_id?: string
  title?: string
  block_type?: string
  body?: Record<string, unknown>
  canonical_source_anchor?: Record<string, unknown> | null
  knowledge_point_key?: string | null
  stale?: boolean
}

interface SceneData {
  scene: {
    scene_id?: string
    title?: string
    position?: number
    chapter_key?: string | null
  }
  actions: Array<{ action_type?: string; payload?: { text?: string } }>
  blocks: BlockData[]
}

function asSceneData(value: unknown): SceneData[] {
  const raw = (value as { scenes?: unknown })?.scenes
  if (!Array.isArray(raw)) return []
  return raw as SceneData[]
}

const scenes = computed<SceneData[]>(() => asSceneData(props.courseData))
const activeIndex = ref(0)
const activeScene = computed<SceneData | null>(
  () => scenes.value[activeIndex.value] ?? null,
)
const contentHash = computed<string>(() => {
  const raw = props.courseData as { content_revision_hash?: string } | null
  return raw?.content_revision_hash ?? ''
})

function speechTexts(scene: SceneData | null): string[] {
  if (!scene) return []
  return scene.actions
    .filter((a) => a.action_type === 'speech' && a.payload?.text)
    .map((a) => a.payload?.text ?? '')
}

/** body 文本化（与后端 PPTX 版式同源映射，保持内容一致）。 */
function bodyLines(block: BlockData): string[] {
  const body = block.body ?? {}
  const lines: string[] = []
  switch (block.block_type) {
    case 'paragraph':
    case 'summary':
      lines.push(String(body.text ?? ''))
      break
    case 'concept': {
      lines.push(String(body.text ?? ''))
      const terms = Array.isArray(body.key_terms) ? (body.key_terms as string[]) : []
      if (terms.length) lines.push(`关键术语：${terms.join('、')}`)
      break
    }
    case 'example': {
      if (body.title) lines.push(`示例：${String(body.title)}`)
      lines.push(String(body.text ?? ''))
      break
    }
    case 'steps': {
      const steps = Array.isArray(body.steps) ? (body.steps as string[]) : []
      steps.forEach((s, i) => lines.push(`${i + 1}. ${s}`))
      break
    }
    case 'code': {
      lines.push(`代码（${String(body.language ?? '')}）：`)
      lines.push(...String(body.code ?? '').split('\n'))
      if (body.explanation) lines.push(`说明：${String(body.explanation)}`)
      break
    }
    case 'quiz': {
      lines.push(`题目：${String(body.question ?? '')}`)
      const options = Array.isArray(body.options) ? (body.options as string[]) : []
      options.forEach((opt, i) => lines.push(`  ${String.fromCharCode(65 + i)}. ${opt}`))
      if (body.explanation) lines.push(`解析：${String(body.explanation)}`)
      break
    }
    case 'diagram': {
      if (body.caption) lines.push(`图表：${String(body.caption)}`)
      if (body.description) lines.push(String(body.description))
      break
    }
    case 'concept_map': {
      if (body.description) lines.push(String(body.description))
      const nodes = Array.isArray(body.nodes) ? (body.nodes as string[]) : []
      if (nodes.length) lines.push(`节点：${nodes.join('、')}`)
      const edges = Array.isArray(body.edges) ? (body.edges as string[]) : []
      if (edges.length) lines.push(`关系：${edges.join('；')}`)
      break
    }
    case 'knowledge_gap':
      lines.push(`【知识缺口】${String(body.note ?? '')}`)
      break
    default:
      lines.push(`[${block.block_type ?? 'unknown'}]（暂不支持该版式）`)
  }
  return lines.filter((l) => l.trim())
}

function footer(block: BlockData): string {
  const anchor = block.canonical_source_anchor
  const parts: string[] = []
  if (anchor && typeof anchor === 'object') {
    const kv = Object.entries(anchor)
      .filter(([, v]) => v !== null && v !== undefined)
      .map(([k, v]) => `${k}=${String(v)}`)
    if (kv.length) parts.push(`来源:${kv.join(' ')}`)
  }
  if (block.knowledge_point_key) parts.push(`知识点:${block.knowledge_point_key}`)
  if (!parts.length) return '【知识不足】本页未补充无来源内容'
  return parts.join(' | ')
}
</script>

<template>
  <main class="min-h-screen bg-slate-50 p-6 text-slate-800">
    <header class="mx-auto max-w-4xl">
      <h1 class="text-2xl font-bold">EduAGent 离线课程</h1>
      <p v-if="contentHash" class="mt-1 text-xs text-slate-500">
        内容快照 revision: {{ contentHash.slice(0, 16) }}…
      </p>
      <p v-if="!scenes.length" class="mt-4 rounded bg-amber-50 p-3 text-sm text-amber-700">
        未找到课程数据（离线包注入失败或课程为空）。
      </p>
    </header>

    <nav v-if="scenes.length" class="mx-auto mt-4 max-w-4xl">
      <label class="text-sm text-slate-600">章节/场景：</label>
      <select
        v-model.number="activeIndex"
        class="ml-2 rounded border border-slate-300 bg-white px-3 py-1.5 text-sm"
      >
        <option v-for="(s, i) in scenes" :key="s.scene.scene_id" :value="i">
          {{ s.scene.position }}. {{ s.scene.title }}
        </option>
      </select>

      <div class="mt-6 space-y-4">
        <section
          v-for="(b, i) in activeScene?.blocks ?? []"
          :key="i"
          class="rounded-lg border border-slate-200 bg-white p-5 shadow-sm"
        >
          <h2 class="text-lg font-semibold text-slate-900">
            {{ b.title || b.block_id }}
            <span v-if="b.stale" class="ml-2 rounded bg-amber-100 px-2 py-0.5 text-xs text-amber-700">
              stale
            </span>
          </h2>
          <ul class="mt-2 list-disc space-y-1 pl-5 text-sm leading-6">
            <li v-for="(line, j) in bodyLines(b)" :key="j">{{ line }}</li>
          </ul>
          <p class="mt-3 border-t border-slate-100 pt-2 text-xs text-slate-400">
            {{ footer(b) }}
          </p>
        </section>

        <p
          v-for="(t, i) in speechTexts(activeScene)"
          :key="`speech-${i}`"
          class="rounded border-l-4 border-indigo-400 bg-indigo-50 p-3 text-sm text-indigo-900"
        >
          💬 {{ t }}
        </p>
      </div>
    </nav>
  </main>
</template>
