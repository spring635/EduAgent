<script setup lang="ts">
/**
 * Stage 9 Typed Block renderer.
 *
 * The API decoder normally guarantees the prop contract.  This component
 * decodes once more at its public boundary so a direct/legacy caller cannot
 * turn malformed content into an apparently valid empty lesson.
 */
import { computed } from 'vue'

import {
  decodeBlockProjection,
  isValidatedTypedContentBlock,
  TYPED_BLOCK_CONTRACT_VERSION,
  type BlockProjection,
  type RenderableContentBlock,
} from '@/api/typedBlock'
import { getBlockRenderModel, type BlockRenderModel } from './typedBlockRenderers'

const props = defineProps<{
  projection: unknown
}>()

const unavailableBlock: RenderableContentBlock = {
  schema_version: 'typed.block.unavailable',
  block_id: 'unavailable-block',
  block_type: 'unavailable',
  block_category: 'optional_presentation',
  course_id: 0,
  position: 0,
  title: '内容不可用',
  body: null,
  difficulty: 'foundational',
  display_hint: null,
  knowledge_point_key: null,
  knowledge_point_id: null,
  knowledge_point_version: null,
  canonical_source_anchor: null,
  inherits_from: null,
  knowledge_tags: [],
  execution_mode: 'unknown',
  provider_role: 'none',
  data_scope: 'formal',
  formal_gate_refs: [],
  audit_status: 'rejected',
  validator_version: 'unavailable',
  stale: true,
  governance_revision: 0,
  revision_hash: null,
  legacy: false,
  legacy_from: null,
  legacy_production_mode: null,
  created_at: null,
  updated_at: null,
}

const safeProjection = computed<BlockProjection | null>(() => {
  try {
    return decodeBlockProjection(props.projection)
  } catch {
    return null
  }
})

const block = computed<RenderableContentBlock>(() => safeProjection.value?.block ?? unavailableBlock)
const validatedBlock = computed(() => (
  isValidatedTypedContentBlock(block.value) ? block.value : null
))
const knownVersion = computed(() => validatedBlock.value?.schema_version === TYPED_BLOCK_CONTRACT_VERSION)
const isRequired = computed(() => (
  block.value.block_category === 'required_knowledge'
  || block.value.block_category === 'required_assessment'
))
const degraded = computed(() => safeProjection.value?.render_state === 'optional_unknown_version')
const showContent = computed(() => knownVersion.value && validatedBlock.value !== null)
const renderModel = computed<BlockRenderModel | null>(() => (
  validatedBlock.value ? getBlockRenderModel(validatedBlock.value) : null
))

const categoryLabel = computed(() => {
  const labels: Record<string, string> = {
    required_knowledge: '必需知识',
    required_assessment: '必需测评',
    optional_presentation: '可选表现',
    knowledge_gap: '知识缺口',
  }
  return labels[block.value.block_category] ?? '未知分类'
})

const executionModeLabel = computed(() => {
  const labels: Record<string, string> = {
    real_provider: '真实 Provider',
    offline_rule: '离线规则',
    seed: 'Seed 数据',
    mock: 'Mock',
    fallback: 'Fallback',
    human_authored: '人工撰写',
    unknown: '生产方式未知',
  }
  return labels[block.value.execution_mode] ?? '生产方式未知'
})

const scopeLabel = computed(() => ({
  formal: '正式内容范围',
  demo: 'Demo 演示范围',
  test: 'Test 测试范围',
}[block.value.data_scope] ?? '未知范围'))

const truthStatusLabel = computed(() => (
  block.value.data_scope === 'formal'
    ? '正式范围；仍须以独立正式门禁为准'
    : '非正式范围；不得作为正式内容使用'
))

const nonRealExecution = computed(() => (
  ['seed', 'mock', 'fallback', 'offline_rule', 'unknown'].includes(block.value.execution_mode)
))

const legacyProductionLabel = computed(() => {
  if (!block.value.legacy || !block.value.legacy_production_mode) return ''
  return block.value.legacy_production_mode === 'legacy_unknown'
    ? '生产方式无法证明'
    : '生产方式证据未验证'
})

function optionLabel(index: number) {
  return String.fromCharCode(65 + index)
}
</script>

<template>
  <article
    v-if="safeProjection"
    class="typed-block"
    :data-category="block.block_category"
    :data-degraded="degraded"
    :data-testid="`typed-block-${block.block_id}`"
  >
    <header class="typed-block__header">
      <span
        class="typed-block__category"
        :data-testid="`typed-block-category-${block.block_id}`"
      >
        {{ categoryLabel }}
      </span>
      <h3 class="typed-block__title">
        {{ block.title }}
      </h3>
      <span
        class="typed-block__badge"
        :data-testid="`typed-block-scope-${block.block_id}`"
      >
        {{ scopeLabel }}
      </span>
      <span
        class="typed-block__badge"
        :data-testid="`typed-block-mode-${block.block_id}`"
      >
        {{ executionModeLabel }}
      </span>
      <span
        class="typed-block__truth"
        :data-testid="`typed-block-truth-${block.block_id}`"
      >
        真值标签：{{ block.data_scope }} / {{ block.execution_mode }}；{{ truthStatusLabel }}
      </span>
      <span
        v-if="block.legacy"
        class="typed-block__badge typed-block__badge--legacy"
      >
        legacy{{ block.legacy_from ? `:${block.legacy_from}` : '' }}
      </span>
      <span
        v-if="block.stale"
        class="typed-block__badge typed-block__badge--stale"
      >
        stale
      </span>
      <span
        v-if="block.provider_role !== 'none'"
        class="typed-block__badge"
      >
        role:{{ block.provider_role }}
      </span>
      <span
        v-if="legacyProductionLabel"
        class="typed-block__badge typed-block__badge--legacy"
        data-testid="typed-block-legacy-mode"
      >
        {{ legacyProductionLabel }}
      </span>
      <span
        v-if="block.governance_revision > 0"
        class="typed-block__badge"
        :data-testid="`typed-block-governance-${block.block_id}`"
      >
        gov:{{ block.governance_revision }}
      </span>
      <span
        v-if="block.audit_status === 'warning'"
        class="typed-block__badge"
      >
        audit:warning
      </span>
    </header>

    <div
      v-if="nonRealExecution"
      class="typed-block__seed-warning"
      data-testid="typed-block-nonreal-mode"
      role="status"
    >
      内容生产方式为 {{ executionModeLabel }}，并非真实现场生成，不得作为正式内容发布。
    </div>

    <div
      v-if="degraded"
      class="typed-block__degraded"
      data-testid="typed-block-unknown-version"
      role="status"
    >
      <p v-if="isRequired">
        内容不可用：未知合同版本 {{ block.schema_version }}
      </p>
      <p v-else>
        该可选表现块使用未知合同版本，已安全降级（{{ block.schema_version }}）。
      </p>
    </div>

    <div
      v-else-if="showContent && renderModel"
      class="typed-block__body"
    >
      <template v-if="renderModel.kind === 'steps'">
        <ol
          class="typed-block__steps"
          :aria-label="`${block.title} 步骤`"
        >
          <li
            v-for="(step, index) in renderModel.steps"
            :key="`${block.block_id}-${index}`"
          >
            {{ step }}
          </li>
        </ol>
      </template>

      <template v-else-if="renderModel.kind === 'code'">
        <figure class="typed-block__code">
          <figcaption>代码语言：{{ renderModel.language }}</figcaption>
          <pre><code :class="`language-${renderModel.language}`">{{ renderModel.code }}</code></pre>
          <p
            v-if="renderModel.explanation"
            class="typed-block__line"
          >
            说明：{{ renderModel.explanation }}
          </p>
        </figure>
      </template>

      <section
        v-else-if="renderModel.kind === 'quiz'"
        class="typed-block__quiz"
        role="group"
        :aria-label="`Quiz: ${block.title}`"
      >
        <p class="typed-block__quiz-question">
          {{ renderModel.question }}
        </p>
        <ol
          class="typed-block__quiz-options"
          type="A"
        >
          <li
            v-for="(option, index) in renderModel.options"
            :key="`${block.block_id}-option-${index}`"
          >
            {{ option }}
          </li>
        </ol>
        <p
          v-if="renderModel.answerIndex !== null"
          class="typed-block__quiz-answer"
        >
          答案：{{ optionLabel(renderModel.answerIndex) }}
        </p>
        <p
          v-if="renderModel.explanation"
          class="typed-block__line"
        >
          解析：{{ renderModel.explanation }}
        </p>
      </section>

      <template v-else>
        <p
          v-for="(line, index) in renderModel.lines"
          :key="`${block.block_id}-${index}`"
          class="typed-block__line"
        >
          {{ line }}
        </p>
        <p
          v-if="renderModel.lines.length === 0"
          class="typed-block__empty"
          data-testid="typed-block-empty"
        >
          （无文本内容）
        </p>
      </template>
    </div>

    <footer
      v-if="!safeProjection.publishable"
      class="typed-block__gate"
      :data-testid="`typed-block-gate-${block.block_id}`"
    >
      <p>不可发布为正式内容</p>
      <ul v-if="safeProjection.publish_blockers.length > 0">
        <li
          v-for="(reason, index) in safeProjection.publish_blockers"
          :key="index"
        >
          {{ reason }}
        </li>
      </ul>
    </footer>
  </article>

  <article
    v-else
    class="typed-block typed-block--unavailable"
    data-testid="typed-block-contract-invalid"
    role="status"
  >
    <h3>内容不可用</h3>
    <p>结构化内容合同校验失败，已拒绝渲染该内容。</p>
  </article>
</template>

<style scoped>
.typed-block {
  display: grid;
  gap: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 16px;
  background: #fff;
  color: #1e293b;
}

.typed-block--unavailable,
.typed-block__degraded,
.typed-block__gate {
  border-color: #fecaca;
  background: #fef2f2;
  color: #991b1b;
}

.typed-block__header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.typed-block__title {
  width: 100%;
  margin: 0;
  font-size: 18px;
}

.typed-block__category,
.typed-block__badge,
.typed-block__truth {
  border-radius: 999px;
  padding: 3px 8px;
  background: #eef2ff;
  color: #3730a3;
  font-size: 12px;
}

.typed-block__truth { background: #ecfeff; color: #155e75; }
.typed-block__badge--legacy { background: #fef3c7; color: #92400e; }
.typed-block__badge--stale { background: #fee2e2; color: #991b1b; }
.typed-block__seed-warning { padding: 10px 12px; border-radius: 8px; background: #fef3c7; color: #92400e; }
.typed-block__degraded,
.typed-block__gate { border: 1px solid #fecaca; border-radius: 8px; padding: 10px 12px; }
.typed-block__degraded p,
.typed-block__gate p,
.typed-block__gate ul,
.typed-block__line { margin: 0; }
.typed-block__body { display: grid; gap: 10px; line-height: 1.75; }
.typed-block__steps,
.typed-block__quiz-options { margin: 0; padding-left: 24px; }
.typed-block__code { margin: 0; }
.typed-block__code figcaption { margin-bottom: 6px; color: #475569; font-size: 13px; }
.typed-block__code pre { overflow: auto; margin: 0; padding: 12px; border-radius: 8px; background: #0f172a; color: #e2e8f0; }
.typed-block__quiz { display: grid; gap: 8px; }
.typed-block__quiz-question,
.typed-block__quiz-answer { margin: 0; font-weight: 600; }
.typed-block__empty { margin: 0; color: #64748b; }

@media (max-width: 640px) {
  .typed-block { padding: 12px; }
  .typed-block__truth { width: 100%; }
}
</style>
