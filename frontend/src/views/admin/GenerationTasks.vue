<template>
  <AdminCollectionPage
    title="生成任务"
    eyebrow="GENERATION TRACE"
    description="仅显示持久化任务的安全运行投影；原始输入、模型输出和错误文本不会进入管理界面。"
    :columns="columns"
    :loader="load"
    :query-key="queryKey"
    @row-click="openTask"
  >
    <template #filters>
      <el-input
        v-model="keyword"
        clearable
        placeholder="任务 ID / 用户 / 课程"
        style="width:240px"
      /><el-select
        v-model="status"
        clearable
        placeholder="任务状态"
        style="width:150px"
      >
        <el-option
          label="创建中"
          value="created"
        /><el-option
          label="运行中"
          value="running"
        /><el-option
          label="已完成"
          value="completed"
        /><el-option
          label="已失败"
          value="failed"
        /><el-option
          label="已取消"
          value="cancelled"
        />
      </el-select><el-select
        v-model="source"
        clearable
        placeholder="内容来源"
        style="width:150px"
      >
        <el-option
          label="真实 LLM"
          value="real_llm"
        /><el-option
          label="Seed"
          value="seed"
        /><el-option
          label="规则 fallback"
          value="rule_fallback"
        /><el-option
          label="Mock / test double"
          value="mock"
        /><el-option
          label="未知"
          value="unknown"
        />
      </el-select><el-input
        v-model="stage"
        clearable
        placeholder="阶段代码"
        style="width:150px"
      /><el-input
        v-model="provider"
        clearable
        placeholder="Provider"
        style="width:150px"
      /><el-select
        v-model="repair"
        clearable
        placeholder="是否 repair"
        style="width:140px"
      >
        <el-option
          label="发生 repair"
          value="yes"
        /><el-option
          label="未发生 repair"
          value="no"
        />
      </el-select><el-select
        v-model="fallback"
        clearable
        placeholder="是否 fallback"
        style="width:150px"
      >
        <el-option
          label="发生 fallback"
          value="yes"
        /><el-option
          label="未发生 fallback"
          value="no"
        />
      </el-select><el-select
        v-model="qualityGate"
        clearable
        placeholder="质量门"
        style="width:140px"
      >
        <el-option
          label="已完成"
          value="completed"
        /><el-option
          label="失败"
          value="failed"
        /><el-option
          label="已取消"
          value="cancelled"
        />
      </el-select>
    </template>
  </AdminCollectionPage>
</template>
<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { getAdminGenerationTasks } from '@/api/admin'
import AdminCollectionPage from '@/components/admin/AdminCollectionPage.vue'
import type { AdminTableColumn } from '@/components/admin/AdminDataTable.vue'
const router=useRouter(); const keyword=ref(''); const status=ref(''); const source=ref(''); const stage=ref(''); const provider=ref(''); const repair=ref(''); const fallback=ref(''); const qualityGate=ref('')
const queryKey=computed(()=>`${keyword.value}|${status.value}|${source.value}|${stage.value}|${provider.value}|${repair.value}|${fallback.value}|${qualityGate.value}`)
const columns:AdminTableColumn[]=[{key:'task_id',label:'任务 ID',minWidth:88},{key:'status',label:'状态',kind:'status'},{key:'current_stage',label:'当前阶段'},{key:'content_source',label:'来源',kind:'status'},{key:'progress',label:'进度',kind:'progress'},{key:'updated_at',label:'更新时间',kind:'date',minWidth:168}]
function load(params:{page:number;page_size:number},signal:AbortSignal){return getAdminGenerationTasks({...params,keyword:keyword.value||undefined,status:status.value||undefined,source:source.value||undefined,stage:stage.value||undefined,provider:provider.value||undefined,has_repair:repair.value ? repair.value==='yes' : undefined,has_fallback:fallback.value ? fallback.value==='yes' : undefined,quality_gate:qualityGate.value||undefined},{signal})}
function openTask(row:Record<string,unknown>){if(typeof row.task_id==='number')void router.push(`/admin/generation-tasks/${row.task_id}`)}
</script>
