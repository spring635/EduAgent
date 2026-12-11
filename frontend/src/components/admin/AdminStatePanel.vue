<template>
  <section
    v-if="state !== 'ready'"
    class="state-panel"
    :class="`state-${state}`"
    role="status"
  >
    <el-icon
      v-if="state === 'loading'"
      class="is-loading"
    >
      <Loading />
    </el-icon>
    <el-icon v-else>
      <component :is="icon" />
    </el-icon>
    <div>
      <h3>{{ title }}</h3>
      <p>{{ detail }}</p>
    </div>
    <el-button
      v-if="retryable"
      size="small"
      plain
      @click="$emit('retry')"
    >
      重新加载
    </el-button>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { CircleClose, Lock, Loading, WarningFilled } from '@element-plus/icons-vue'
import type { AdminQueryState } from '@/api/admin/types'

const props = defineProps<{ state: AdminQueryState<unknown>['state']; message?: string | null; emptyTitle?: string }>()
defineEmits<{ retry: [] }>()

const title = computed(() => {
  if (props.state === 'loading') return '正在读取管理数据'
  if (props.state === 'empty') return props.emptyTitle || '暂无可展示的数据'
  if (props.state === 'forbidden') return '无访问权限'
  if (props.state === 'timeout') return '请求超时'
  if (props.state === 'cancelled') return '请求已取消'
  return '数据暂时不可用'
})
const detail = computed(() => props.message || '该状态不会以演示或随机数据替代。')
const icon = computed(() => (props.state === 'forbidden' ? Lock : props.state === 'error' ? CircleClose : WarningFilled))
const retryable = computed(() => ['empty', 'error', 'timeout'].includes(props.state))
</script>

<style scoped lang="scss">
.state-panel { min-height:160px; display:flex; align-items:center; justify-content:center; gap:14px; padding:28px; border:1px dashed #c8d5e5; border-radius:14px; color:#607087; background:rgba(255,255,255,.76); }
.state-panel :deep(.el-icon) { font-size:28px; color:#3978c5; }
.state-error :deep(.el-icon), .state-forbidden :deep(.el-icon) { color:#ba1a1a; }
h3 { margin:0 0 5px; color:#1b2d45; font-size:15px; }
p { margin:0; color:#68788e; font-size:13px; line-height:1.55; max-width:480px; }
</style>
