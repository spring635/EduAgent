<template>
  <section>
    <AdminPageHeader
      title="知识文档详情"
      eyebrow="STAGE 12A READ-ONLY GOVERNANCE"
      description="文档版本快照与解析事实，全部只读。"
    >
      <template #actions>
        <el-button
          plain
          @click="router.push('/admin/governance/documents')"
        >
          返回文档列表
        </el-button>
      </template>
    </AdminPageHeader>
    <AdminStatePanel
      v-if="state !== 'ready'"
      :state="state"
      :message="message"
      @retry="reload"
    />
    <template v-else-if="doc">
      <article class="doc-card">
        <dl>
          <div v-for="field in fields" :key="field.label">
            <dt>{{ field.label }}</dt>
            <dd>{{ field.value ?? '—' }}</dd>
          </div>
        </dl>
      </article>
      <section class="versions">
        <h3>版本（{{ doc.versions?.length ?? 0 }}）</h3>
        <el-table :data="doc.versions ?? []" stripe>
          <el-table-column prop="version_key" label="版本键" min-width="140" />
          <el-table-column prop="source_version" label="源版本" min-width="120" />
          <el-table-column prop="source_sha256" label="源哈希" min-width="180" show-overflow-tooltip />
          <el-table-column prop="source_size_bytes" label="大小(B)" width="90" />
          <el-table-column prop="media_type" label="媒体类型" min-width="120" />
          <el-table-column prop="parser_name" label="解析器" min-width="120" />
          <el-table-column prop="parse_status" label="解析状态" kind="status" min-width="100" />
          <el-table-column prop="execution_mode" label="执行方式" kind="status" min-width="110" />
          <el-table-column prop="provider_role" label="Provider 角色" min-width="110" />
          <el-table-column prop="data_scope" label="数据作用域" kind="status" min-width="110" />
          <el-table-column prop="created_at" label="创建时间" min-width="150" />
        </el-table>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onScopeDispose, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getAdminGovernanceDocument } from '@/api/admin'
import type { AdminGovernanceDocumentDetail } from '@/api/admin/types'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'

const route = useRoute()
const router = useRouter()
let active = true
let sequence = 0
let controller: AbortController | null = null
const doc = ref<AdminGovernanceDocumentDetail | null>(null)
const state = ref<'loading' | 'ready' | 'error'>('loading')
const message = ref<string | null>(null)

const fields = computed(() => doc.value ? [
  { label: '文档 ID', value: doc.value.id },
  { label: '知识库', value: doc.value.knowledge_base_id },
  { label: '文档键', value: doc.value.document_key },
  { label: '源路径', value: doc.value.source_path },
  { label: '格式', value: doc.value.source_format },
  { label: '数据作用域', value: doc.value.data_scope },
  { label: '状态', value: doc.value.status },
  { label: '标题', value: doc.value.title },
] : [])

async function reload() {
  const current = ++sequence
  controller?.abort()
  controller = new AbortController()
  state.value = 'loading'
  try {
    const data = await getAdminGovernanceDocument(String(route.params.documentId), { signal: controller.signal })
    if (!active || current !== sequence) return
    doc.value = data
    state.value = 'ready'
  } catch (error) {
    if (!active || current !== sequence) return
    doc.value = null
    state.value = 'error'
    message.value = error instanceof Error ? error.message : '文档详情加载失败'
  }
}

watch(() => String(route.params.documentId), reload, { immediate: true })
onScopeDispose(() => {
  active = false
  sequence += 1
  controller?.abort()
})
</script>

<style scoped lang="scss">
.doc-card {
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 12px;
  padding: 16px;

  dl {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px 24px;
    margin: 0;

    div {
      display: flex;
      justify-content: space-between;
      gap: 12px;
      border-bottom: 1px dashed var(--el-border-color-lighter);
      padding: 6px 0;
    }

    dt {
      color: var(--el-text-color-secondary);
      font-size: 13px;
    }

    dd {
      margin: 0;
      font-size: 13px;
      text-align: right;
      word-break: break-all;
    }
  }
}

.versions {
  margin-top: 20px;

  h3 {
    font-size: 15px;
    margin: 0 0 10px;
  }
}
</style>
