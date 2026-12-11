<template>
  <AdminCollectionPage
    title="审计中心"
    eyebrow="TRACEABLE EVENT SOURCES"
    description="审计按来源分别分页，不将不同数据契约拼成虚假的全局事件流。"
    :columns="columns"
    :loader="load"
    :query-key="queryKey"
    empty-title="此来源当前没有可展示的审计事件"
    @row-click="openEvent"
  >
    <template #filters>
      <el-select
        v-model="eventSource"
        style="width:190px"
      >
        <el-option
          label="生成 Agent"
          value="generation_agent"
        /><el-option
          label="Tutor 派发"
          value="tutor_dispatch"
        /><el-option
          label="历史正式验收"
          value="formal_acceptance"
        /><el-option
          label="管理操作"
          value="admin_action"
        />
      </el-select>
      <el-select
        v-model="result"
        clearable
        placeholder="结果"
        style="width:140px"
      >
        <el-option
          label="成功"
          value="success"
        /><el-option
          label="失败"
          value="failed"
        /><el-option
          label="拒绝"
          value="denied"
        /><el-option
          label="阻塞"
          value="blocked"
        />
      </el-select>
      <span class="source-note">管理操作按独立来源分页；仅受控写操作会追加安全审计事件。</span>
    </template>
  </AdminCollectionPage>
</template>
<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { getAdminAuditLogs } from '@/api/admin'
import type { AdminAuditEvent } from '@/api/admin/types'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'
const router=useRouter(); const eventSource=ref<AdminAuditEvent['event_source']>('generation_agent'); const result=ref(''); const queryKey=computed(()=>`${eventSource.value}|${result.value}`)
const columns:AdminTableColumn[]=[{key:'event_id',label:'事件 ID',minWidth:142},{key:'action',label:'动作',minWidth:150},{key:'result',label:'结果',kind:'status'},{key:'safe_error_code',label:'安全错误码',minWidth:140},{key:'created_at',label:'时间',minWidth:168}]
function load(params:{page:number;page_size:number},signal:AbortSignal){return getAdminAuditLogs({...params,event_source:eventSource.value,result:result.value||undefined},{signal})}
function openEvent(row:Record<string,unknown>){if(typeof row.event_id==='string')void router.push(`/admin/audit-logs/${encodeURIComponent(row.event_id)}`)}
</script>
<style scoped lang="scss">.source-note{color:#78889a;font-size:12px}</style>
