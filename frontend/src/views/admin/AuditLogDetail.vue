<template>
  <section>
    <AdminPageHeader
      title="审计事件详情"
      eyebrow="SAFE EVENT PROJECTION"
      description="只展示来源、动作、结果、资源标识和安全元数据；不展示原始请求与响应。"
    >
      <template #actions>
        <el-button
          plain
          @click="goLogs"
        >
          返回审计
        </el-button>
      </template>
    </AdminPageHeader>
    <AdminStatePanel
      v-if="state !== 'ready'"
      :state="state"
      :message="message"
      @retry="reload"
    />
    <template v-else-if="event">
      <AdminStatePanel
        v-if="availability === 'unavailable'"
        state="empty"
        :message="event.reason_code"
        empty-title="该审计事件不可用"
        @retry="reload"
      />
      <article
        v-else-if="event.data"
        class="event-card"
      >
        <dl>
          <div
            v-for="field in fields"
            :key="field.label"
          >
            <dt>{{ field.label }}</dt><dd>
              <AdminStatusTag
                v-if="field.status"
                :value="field.value"
              /><template v-else>
                {{ field.value ?? '—' }}
              </template>
            </dd>
          </div>
        </dl><p>该页面不会返回或渲染原始模型输出、Provider 数据、IP、User-Agent 或隐私字段。</p>
      </article>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getAdminAuditLog } from '@/api/admin'
import type { AdminAuditEvent, AdminAvailability } from '@/api/admin/types'
import { useAdminQuery } from '@/composables/useAdminQuery'
import { formatDateTime } from '@/utils/datetime'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'
import AdminStatusTag from '@/components/admin/AdminStatusTag.vue'

const route = useRoute(); const router = useRouter()
const { value: event, state, message, reload } = useAdminQuery<AdminAvailability<AdminAuditEvent>>((signal) => getAdminAuditLog(String(route.params.eventId), { signal }))
const availability = computed(() => event.value?.availability || 'unavailable')
const fields = computed(() => event.value?.data ? [
  { label: '事件 ID', value: event.value.data.event_id }, { label: '来源', value: event.value.data.event_source, status: true },
  { label: '动作', value: event.value.data.action }, { label: '资源类型', value: event.value.data.resource_type },
  { label: '资源 ID', value: event.value.data.resource_id }, { label: '结果', value: event.value.data.result, status: true },
  { label: '安全错误码', value: event.value.data.safe_error_code }, { label: '时间', value: formatDateTime(event.value.data.created_at) },
  { label: 'Provider 调用', value: event.value.data.provider_called, status: true },
] : [])
function goLogs() { void router.push('/admin/audit-logs') }
onMounted(() => { void reload() })
</script>

<style scoped lang="scss">
.event-card{padding:24px;border:1px solid #dce6f1;background:#fff}.event-card dl{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px;margin:0}.event-card dt{color:#748499;font-size:11px}.event-card dd{margin:7px 0 0;color:#2b4561;font-size:14px}.event-card p{margin:30px 0 0;padding-top:14px;border-top:1px solid #e6edf4;color:#728297;font-size:12px}
</style>
