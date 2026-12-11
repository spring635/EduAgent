<template>
  <section>
    <AdminPageHeader
      title="知识库详情"
      eyebrow="MANIFEST AND CHUNK PROJECTION"
      description="路径保持相对化；切片仅展示安全摘录、哈希和校验状态，且 verification_status 不等于 validated。"
    >
      <template #actions>
        <el-button
          plain
          @click="goBases"
        >
          返回知识库
        </el-button>
      </template>
    </AdminPageHeader>
    <AdminStatePanel
      v-if="state !== 'ready'"
      :state="state"
      :message="message"
      @retry="reload"
    />
    <template v-else-if="knowledgeBase">
      <div class="summary">
        <div><p>{{ knowledgeBase.knowledge_base_id }}</p><h3>{{ knowledgeBase.name }}</h3><span>{{ knowledgeBase.description || '—' }}</span></div><div><AdminStatusTag :value="knowledgeBase.manifest_status" /><AdminStatusTag :value="knowledgeBase.embedding_status" /><AdminStatusTag :value="knowledgeBase.index_status" /></div>
      </div><div class="detail-grid">
        <section>
          <h3>资料清单</h3><ul v-if="knowledgeBase.documents?.length">
            <li
              v-for="document in knowledgeBase.documents"
              :key="document.resource_id"
            >
              <b>{{ document.title }}</b><span>{{ document.relative_path || '相对路径不可用' }}</span>
            </li>
          </ul><p v-else>
            无安全资料清单。
          </p>
        </section><section>
          <h3>切片投影</h3><ul v-if="knowledgeBase.chunks?.length">
            <li
              v-for="chunk in knowledgeBase.chunks"
              :key="chunk.chunk_id"
            >
              <b>{{ chunk.chunk_id }}</b><span>{{ chunk.verification_status || 'verification unavailable' }}</span>
            </li>
          </ul><p v-else>
            无安全切片投影。
          </p>
        </section>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getAdminKnowledgeBase } from '@/api/admin'
import type { AdminKnowledgeBaseDetail } from '@/api/admin/types'
import { useAdminQuery } from '@/composables/useAdminQuery'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'
import AdminStatusTag from '@/components/admin/AdminStatusTag.vue'
const route = useRoute(); const router = useRouter()
const { value: knowledgeBase, state, message, reload } = useAdminQuery<AdminKnowledgeBaseDetail>((signal) => getAdminKnowledgeBase(String(route.params.knowledgeBaseId), { signal }))
function goBases() { void router.push('/admin/knowledge-bases') }
onMounted(() => { void reload() })
</script>

<style scoped lang="scss">
.summary{display:flex;justify-content:space-between;gap:18px;padding:20px;border:1px solid #dce6f1;background:#fff}.summary p{margin:0;color:#748499;font-size:12px}.summary h3{margin:7px 0;color:#1e3956}.summary span{color:#718197;font-size:13px}.summary>div:last-child{display:flex;align-items:flex-start;gap:8px;flex-wrap:wrap}.detail-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:18px}.detail-grid section{padding:18px;border:1px solid #dce6f1;background:#fff}.detail-grid h3{margin:0;color:#27415c;font-size:15px}.detail-grid ul{margin:13px 0 0;padding:0;list-style:none}.detail-grid li{display:flex;justify-content:space-between;gap:12px;padding:10px 0;border-bottom:1px solid #edf2f6}.detail-grid li b{color:#38516a;font-size:13px}.detail-grid li span,.detail-grid p{color:#78889a;font-size:12px}
</style>
