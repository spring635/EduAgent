<template>
  <section
    class="source-notice"
    :class="`source-notice--${summary.content_source}`"
    data-testid="generation-source-notice"
    aria-live="polite"
  >
    <div class="source-notice__header">
      <div>
        <span class="source-notice__eyebrow">内容来源</span>
        <h3>{{ sourceLabel }}</h3>
      </div>
      <div class="source-notice__identity">
        <code class="source-notice__code">{{ sourceCode }}</code>
        <span v-if="visibility === 'full'" class="source-notice__contract">契约 {{ summary.contract_version }}</span>
      </div>
    </div>

    <p v-if="summary.source_notice" class="source-notice__message">
      {{ summary.source_notice }}
    </p>

    <div
      v-if="visibility === 'full' && (summary.content_source === 'real_llm' || summary.provider || summary.model)"
      class="source-notice__facts"
    >
      <span>Provider：{{ summary.provider || '未提供' }}</span>
      <span>模型：{{ summary.model || '未提供' }}</span>
      <span v-if="summary.content_source === 'real_llm' && completedLlmStages.length">
        已完成实时阶段：{{ completedLlmStages.join('、') }}
      </span>
      <span v-if="summary.resource_contract_version">
        资源契约：{{ summary.resource_contract_version }}
      </span>
      <span v-if="summary.quality_gate_version">
        质量门禁：{{ summary.quality_gate_version }}
      </span>
    </div>

    <div
      v-if="summary.profile_source === 'seed'"
      class="source-notice__profile"
      data-testid="profile-source"
    >
      Seed 画像（{{ summary.profile_seed_version || '版本未提供' }}）用于个性化输入；它不代表课程内容来自 Seed。
    </div>

    <div
      v-if="visibility === 'full' && hasReusedExecution"
      class="source-notice__warning source-notice__warning--reuse"
      data-testid="reuse-warning"
      role="status"
    >
      <strong>复用既有生成内容</strong>
      <span>本次没有重新执行全部模型阶段。</span>
      <span v-if="summary.origin_task_id">来源任务 {{ summary.origin_task_id }}。</span>
    </div>

    <div
      v-if="summary.seed_involved"
      class="source-notice__warning source-notice__warning--seed"
      data-testid="seed-warning"
      role="status"
    >
      <strong>Seed 内容提示</strong>
      <span>最终内容包含 Seed 演示数据，版本：{{ summary.seed_version || '未提供' }}。</span>
    </div>

    <div
      v-if="summary.content_source === 'mock'"
      class="source-notice__warning source-notice__warning--mock"
      data-testid="mock-warning"
      :role="isProduction ? 'alert' : 'status'"
    >
      <strong>{{ isProduction ? '配置错误：生产环境启用了模拟内容' : '模拟内容' }}</strong>
      <span>该结果不是实时模型生成，不应用作真实学习成果。</span>
    </div>

    <div v-if="summary.fallback_used" class="source-notice__warning source-notice__warning--fallback">
      <strong>稳定兜底</strong>
      <template v-if="visibility === 'full'">
        <span>原因：{{ summary.fallback_reason || summary.fallback_reasons.join('、') || '未提供' }}</span>
        <span>阶段：{{ summary.fallback_stages.join('、') || '未提供' }}</span>
      </template>
      <span v-else>为保证内容可用，部分生成环节采用了稳定兜底处理。</span>
    </div>

    <div v-if="visibility === 'full' && breakdown.length" class="source-notice__breakdown">
      <span class="source-notice__eyebrow">阶段来源</span>
      <ul>
        <li v-for="stage in breakdown" :key="stage.stage_code">
          <strong>{{ stage.display_name }}</strong>
          <code>{{ stage.stage_code }}</code>
          <span>{{ stage.source }}</span>
          <span
            v-if="stage.provider || stage.model"
            data-testid="stage-provider-model"
          >
            Provider：{{ stage.provider || '未提供' }}；模型：{{ stage.model || '未提供' }}
          </span>
          <span
            v-if="stage.execution_mode !== 'live'"
            data-testid="stage-execution-mode"
          >
            执行方式：{{ executionModeLabels[stage.execution_mode] }}
          </span>
          <span
            v-if="stage.execution_mode === 'reused'"
            data-testid="stage-origin"
          >
            来源任务 {{ stage.origin_task_id || '未提供' }}；原始来源 {{ stage.origin_source || 'unknown' }}
          </span>
          <span v-if="stage.fallback_reason">{{ stage.fallback_reason }}</span>
        </li>
      </ul>
    </div>

    <div v-if="visibility === 'full'" class="source-notice__metrics">
      <span>请求 {{ summary.attempt_count }} 次</span>
      <span>重试 {{ summary.retry_count }} 次</span>
      <span>修复 {{ summary.repair_count }} 次</span>
      <span v-if="summary.partial_output && summary.partial_recovered">部分输出已恢复</span>
      <span v-else-if="summary.partial_output">存在未恢复的部分输出</span>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { GenerationSourceSummary, StageSourceSummary } from '@/types/generation-source'

const props = withDefaults(defineProps<{
  summary: GenerationSourceSummary
  visibility?: 'full' | 'user-safe'
}>(), {
  visibility: 'full',
})
const isProduction = import.meta.env.PROD

const sourceLabels: Record<GenerationSourceSummary['content_source'], string> = {
  real_llm: '真实模型生成',
  mixed: '混合来源',
  rule_fallback: '规则回退',
  seed: 'Seed 固定演示数据',
  mock: '模拟内容',
  unknown: '来源未验证',
}

const executionModeLabels: Record<StageSourceSummary['execution_mode'], string> = {
  live: '实时',
  seed_fixture: 'Seed 固定数据',
  test_double: '测试替身',
  reused: '复用',
  deterministic: '确定性处理',
}

const sourceLabel = computed(() => sourceLabels[props.summary.content_source])
const sourceCode = computed(() => props.summary.content_source.toUpperCase())
const breakdown = computed<StageSourceSummary[]>(() =>
  Object.values(props.summary.source_breakdown).filter(
    (stage): stage is StageSourceSummary => Boolean(stage),
  ),
)
const hasReusedExecution = computed(() =>
  props.summary.execution_mode === 'reused'
  || breakdown.value.some((stage) => stage.execution_mode === 'reused'),
)
const completedLlmStages = computed(() =>
  props.summary.required_llm_stages.filter((stageCode) => {
    const stage = props.summary.source_breakdown[stageCode]
    return stage?.source === 'llm'
      && stage.execution_mode === 'live'
      && stage.final_attempt_count > 0
      && stage.output_complete
  }),
)
</script>

<style scoped>
.source-notice { display: grid; gap: 12px; padding: 18px; border: 1px solid #dbe4f0; border-left: 4px solid #64748b; border-radius: 14px; background: #fff; color: #243042; }
.source-notice--real_llm { border-left-color: #0f766e; }
.source-notice--mixed { border-left-color: #7c3aed; }
.source-notice--rule_fallback { border-left-color: #b45309; }
.source-notice--seed { border-left-color: #0369a1; }
.source-notice--mock, .source-notice--unknown { border-left-color: #b91c1c; }
.source-notice__header, .source-notice__facts, .source-notice__metrics, .source-notice__warning { display: flex; flex-wrap: wrap; gap: 8px 16px; align-items: center; }
.source-notice__header { justify-content: space-between; }
.source-notice__identity { display: inline-flex; align-items: center; gap: 8px; }
.source-notice__code { padding: 2px 6px; color: #475569; border-radius: 5px; background: #f1f5f9; font-size: 11px; }
.source-notice__header h3 { margin: 2px 0 0; font-size: 17px; }
.source-notice__eyebrow { color: #64748b; font-size: 12px; letter-spacing: .08em; text-transform: uppercase; }
.source-notice__contract { color: #64748b; font-size: 12px; }
.source-notice__message { margin: 0; line-height: 1.6; }
.source-notice__facts, .source-notice__metrics { color: #526176; font-size: 13px; }
.source-notice__profile, .source-notice__warning { padding: 10px 12px; border-radius: 9px; background: #f1f5f9; font-size: 13px; }
.source-notice__warning--seed { background: #e0f2fe; color: #075985; }
.source-notice__warning--mock { background: #fee2e2; color: #991b1b; }
.source-notice__warning--fallback { background: #fef3c7; color: #92400e; }
.source-notice__warning--reuse { background: #ede9fe; color: #5b21b6; }
.source-notice__breakdown ul { display: grid; gap: 6px; margin: 6px 0 0; padding: 0; list-style: none; }
.source-notice__breakdown li { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; font-size: 13px; }
.source-notice__breakdown code { padding: 2px 6px; border-radius: 5px; background: #f1f5f9; }
</style>
