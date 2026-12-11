<template>
  <section>
    <AdminPageHeader
      title="系统状态"
      eyebrow="SAFE SYSTEM PROJECTION"
      description="只展示白名单运行状态，不展示 Base URL、密钥、数据库 URL、环境文件或 Provider 原始响应。"
    >
      <template #actions>
        <el-button
          plain
          :icon="Refresh"
          @click="reload"
        >
          刷新
        </el-button>
      </template>
    </AdminPageHeader>
    <AdminStatePanel
      v-if="state !== 'ready'"
      :state="state"
      :message="message"
      @retry="reload"
    />
    <template v-else-if="system">
      <div
        v-if="system.includes_demo"
        class="demo-banner"
      >
        演示数据模式已启用。
      </div><div class="system-grid">
        <article
          v-for="field in fields"
          :key="field.label"
        >
          <span>{{ field.label }}</span><AdminStatusTag
            v-if="field.status"
            :value="field.value"
          /><b v-else>{{ field.value ?? '—' }}</b>
        </article>
      </div><section class="flags">
        <h3>功能开关</h3><div
          v-if="system.feature_flags?.length"
          class="flag-grid"
        >
          <div
            v-for="flag in system.feature_flags"
            :key="flag.key"
          >
            <span>{{ flag.key }}</span><AdminStatusTag
              :value="flag.enabled"
              fallback="unavailable"
            />
          </div>
        </div><p v-else>
          当前没有可安全展示的功能开关。
        </p>
      </section><section class="formal">
        <h3>历史正式验收快照</h3><div
          v-if="system.formal_gate"
          class="snapshot"
        >
          <AdminStatusTag :value="system.formal_gate.overall_gate || system.formal_gate.statuses?.PHASE4_6_EXIT_GATE" /><span
            v-for="(gateValue, key) in system.formal_gate.statuses"
            :key="key"
          >{{ key }}={{ gateValue }}</span>
        </div><p v-else>
          快照不可用，未替代为实时或通过状态。
        </p>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { getAdminSystemStatus } from '@/api/admin'
import type { AdminSystemStatus } from '@/api/admin/types'
import { useAdminQuery } from '@/composables/useAdminQuery'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'
import AdminStatusTag from '@/components/admin/AdminStatusTag.vue'
const { value: system, state, message, reload } = useAdminQuery<AdminSystemStatus>((signal) => getAdminSystemStatus({ signal }))
const fields = computed(() => system.value ? [
  { label: '应用环境', value: system.value.app_env }, { label: '应用版本', value: system.value.app_version },
  { label: '提交标识', value: system.value.app_git_commit }, { label: 'Provider 类型', value: system.value.provider_type },
  { label: 'Provider 模型', value: system.value.provider_model }, { label: 'Provider 已配置', value: system.value.provider_configured, status: true },
  { label: 'Provider 历史已验证', value: system.value.provider_verified, status: true }, { label: '数据库', value: system.value.database_status, status: true },
  { label: '知识库清单', value: system.value.knowledge_base_status, status: true }, { label: '向量存储', value: system.value.vector_store_status, status: true },
  { label: '存储可读性', value: system.value.storage_status, status: true },
] : [])
onMounted(() => { void reload() })
</script>

<style scoped lang="scss">
.demo-banner{margin-bottom:16px;padding:11px 14px;border-left:3px solid #9b6500;background:#fff7e5;color:#7d5c14;font-size:13px}.system-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}.system-grid article{min-height:84px;padding:14px;border:1px solid #dce6f1;background:#fff}.system-grid span{display:block;margin-bottom:10px;color:#748499;font-size:11px}.system-grid b{color:#2c4661;font-size:13px;word-break:break-word}.flags,.formal{margin-top:18px;padding:20px;border:1px solid #dce6f1;background:#fff}.flags h3,.formal h3{margin:0 0 15px;color:#29435f;font-size:15px}.flag-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}.flag-grid div,.snapshot{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:11px;border:1px solid #e4ebf2;background:#f8fafc}.flag-grid span,.formal p{color:#718197;font-size:12px}.snapshot{align-items:flex-start;flex-wrap:wrap}.snapshot span{color:#485f78;font-size:11px}
</style>
