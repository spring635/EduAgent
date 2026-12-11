<template>
  <section class="rounded-2xl border border-slate-200 bg-white p-4">
    <header class="flex flex-wrap items-center justify-between gap-2">
      <div class="flex items-center gap-2">
        <h3 class="text-[15px] font-extrabold text-[#071947]">多智能体争议决策过程</h3>
        <span
          class="rounded-md px-2 py-0.5 text-[11px] font-bold"
          :class="stateBadgeClass"
          data-testid="ma-state-badge"
        >
          {{ stateLabel }}
        </span>
      </div>
      <div class="flex items-center gap-2 text-[11px] text-slate-500">
        <span
          v-if="snapshot?.execution_mode"
          class="rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 font-semibold text-slate-700"
          data-testid="ma-execution-mode"
        >
          执行方式：{{ executionModeLabel(snapshot.execution_mode) }}
        </span>
        <span v-if="snapshot" class="font-mono">第 {{ snapshot.current_round }}/{{ snapshot.max_rounds }} 轮</span>
        <span v-if="snapshot" class="font-mono">预算 {{ snapshot.budget_used }}/{{ snapshot.budget_limit }}</span>
      </div>
    </header>

    <p
      v-if="snapshot && snapshot.data_scope !== 'formal'"
      class="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-[11px] font-semibold text-amber-800"
      data-testid="ma-scope-notice"
    >
      当前为 {{ snapshot.data_scope }} 作用域演示（mock 替身 / 规则模拟），不代表真实 Provider 结果。
    </p>

    <div v-if="!trace" class="mt-4 py-6 text-center text-xs text-slate-400" data-testid="ma-empty">
      尚无协作 trace。请先创建并模拟协作任务。
    </div>

    <template v-else>
      <div class="mt-4 grid gap-4 md:grid-cols-2">
        <section data-testid="ma-proposals">
          <h4 class="text-xs font-extrabold text-slate-700">提案（Proposal）</h4>
          <ul class="mt-2 space-y-2">
            <li
              v-for="proposal in trace.proposals"
              :key="proposal.proposal_id"
              class="rounded-lg border border-slate-100 bg-slate-50/60 p-2.5 text-xs"
            >
              <div class="flex items-center justify-between gap-2">
                <strong class="truncate text-slate-700">{{ roleLabel(proposal.role) }}</strong>
                <span class="shrink-0 font-mono text-[10px] text-slate-400">R{{ proposal.round }}</span>
              </div>
              <p class="mt-1 text-slate-600">{{ proposal.claim_summary }}</p>
              <p class="mt-1 text-[10px] text-slate-400">
                {{ executionModeLabel(proposal.execution_mode) }}
                <span v-if="proposal.knowledge_insufficient" class="ml-1 font-bold text-amber-700">知识不足</span>
              </p>
            </li>
          </ul>
        </section>

        <section data-testid="ma-critiques">
          <h4 class="text-xs font-extrabold text-slate-700">反驳（Critique）</h4>
          <ul class="mt-2 space-y-2">
            <li
              v-for="critique in trace.critiques"
              :key="critique.critique_id"
              class="rounded-lg border border-slate-100 bg-slate-50/60 p-2.5 text-xs"
            >
              <div class="flex items-center justify-between gap-2">
                <strong class="truncate text-slate-700">{{ roleLabel(critique.critic_role) }}</strong>
                <span
                  class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-bold"
                  :class="stanceClass(critique.stance)"
                >
                  {{ stanceLabel(critique.stance) }}
                </span>
              </div>
              <p class="mt-1 text-[10px] text-slate-400">针对 {{ critique.target_proposal_id }}</p>
            </li>
          </ul>
        </section>

        <section data-testid="ma-votes">
          <h4 class="text-xs font-extrabold text-slate-700">投票（Vote）</h4>
          <ul class="mt-2 space-y-2">
            <li
              v-for="vote in trace.votes"
              :key="vote.vote_id"
              class="flex items-center justify-between gap-2 rounded-lg border border-slate-100 bg-slate-50/60 p-2.5 text-xs"
            >
              <strong class="truncate text-slate-700">{{ roleLabel(vote.voter_role) }}</strong>
              <span class="shrink-0 font-semibold text-slate-600">
                {{ voteLabel(vote.position) }}
                <span class="ml-1 font-mono text-[10px] text-slate-400">{{ Math.round(vote.confidence * 100) }}%</span>
              </span>
            </li>
          </ul>
        </section>

        <section data-testid="ma-revisions">
          <h4 class="text-xs font-extrabold text-slate-700">修订链（Revision）</h4>
          <ul class="mt-2 space-y-2">
            <li
              v-for="revision in trace.revisions"
              :key="revision.revision_id"
              class="rounded-lg border border-indigo-100 bg-indigo-50/50 p-2.5 text-xs"
            >
              <div class="flex items-center justify-between gap-2">
                <strong class="text-indigo-700">{{ revisionKindLabel(revision.kind) }}</strong>
                <span
                  v-if="revision.user_intervention"
                  class="shrink-0 rounded bg-indigo-100 px-1.5 py-0.5 text-[10px] font-bold text-indigo-700"
                >
                  用户干预
                </span>
              </div>
              <p class="mt-1 text-[10px] text-slate-500">目标：{{ revision.changed_target }}（R{{ revision.round }}）</p>
            </li>
            <li v-if="!trace.revisions.length" class="rounded-lg bg-slate-50/60 p-2.5 text-[11px] text-slate-400">
              无用户干预 / Agent 修订。
            </li>
          </ul>
        </section>
      </div>

      <div
        v-if="snapshot && snapshot.state === 'UNRESOLVED'"
        class="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-2 text-xs font-semibold text-amber-800"
        data-testid="ma-unresolved"
      >
        协作未决：输入缺证据 / 平票且规则无法裁决，未形成正式结论（fail closed）。
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import {
  STATE_LABELS,
  executionModeLabel,
} from '@/api/multiAgent'
import type { CollaborationState, MultiAgentTaskSnapshot } from '@/api/multiAgent'

const props = defineProps<{
  snapshot: MultiAgentTaskSnapshot | null
}>()

const trace = computed(() => props.snapshot?.trace ?? null)

const stateLabel = computed(() => (
  props.snapshot ? (STATE_LABELS[props.snapshot.state] ?? props.snapshot.state) : '无任务'
))

const stateBadgeClass = computed(() => {
  const state: CollaborationState | undefined = props.snapshot?.state
  if (state === 'FINALIZED') return 'border-emerald-100 bg-emerald-50 text-emerald-700'
  if (state === 'UNRESOLVED' || state === 'FAILED') return 'border-amber-100 bg-amber-50 text-amber-700'
  if (state === 'CANCELED') return 'border-slate-200 bg-slate-50 text-slate-500'
  return 'border-blue-100 bg-blue-50 text-blue-700'
})

const roleLabelMap: Record<string, string> = {
  diagnosis: '画像诊断',
  retrieval: '知识检索',
  planning: '课程规划',
  generation: '内容生成',
  assessment: '练习测评',
  review: '质量审核',
  arbitrator: '仲裁',
  user: '用户',
}

function roleLabel(role: string): string {
  return roleLabelMap[role] ?? role
}

const stanceLabelMap: Record<string, string> = {
  support: '支持',
  oppose: '反对',
  partial: '部分异议',
}

function stanceLabel(stance: string): string {
  return stanceLabelMap[stance] ?? stance
}

function stanceClass(stance: string): string {
  if (stance === 'oppose') return 'bg-red-50 text-red-600'
  if (stance === 'partial') return 'bg-amber-50 text-amber-700'
  return 'bg-emerald-50 text-emerald-700'
}

const voteLabelMap: Record<string, string> = {
  approve: '同意',
  warning: '带风险通过',
  revise: '需修订',
  remediate: '需补救',
  advance: '推进',
  hold_preview: '暂缓预览',
  abstain: '弃权',
}

function voteLabel(position: string): string {
  return voteLabelMap[position] ?? position
}

const revisionKindLabelMap: Record<string, string> = {
  accept: '接受',
  modify: '修改',
  regenerate: '重生成',
  publish: '发布',
  reject: '拒绝',
}

function revisionKindLabel(kind: string): string {
  return revisionKindLabelMap[kind] ?? kind
}
</script>
