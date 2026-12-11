<template>
  <section>
    <AdminPageHeader
      :title="title"
      :eyebrow="eyebrow"
      :description="description"
    >
      <template #actions>
        <slot name="actions" />
      </template>
    </AdminPageHeader>
    <div
      v-if="$slots.filters"
      class="filter-bar"
    >
      <slot name="filters" />
    </div>
    <AdminStatePanel
      v-if="state !== 'ready'"
      :state="state"
      :message="message"
      :empty-title="emptyTitle"
      @retry="reload"
    />
    <template v-else>
      <AdminStatePanel
        v-if="rows.length === 0"
        state="empty"
        :empty-title="emptyTitle"
        @retry="reload"
      />
      <template v-else>
        <AdminDataTable
          :rows="rows"
          :columns="columns"
          @row-click="$emit('row-click', $event)"
        />
        <div class="pager-row">
          <span>共 {{ pageData.total }} 条</span>
          <el-pagination
            v-model:current-page="page"
            v-model:page-size="pageSize"
            :page-sizes="[20, 50, 100]"
            layout="sizes, prev, pager, next"
            :total="pageData.total"
          />
        </div>
      </template>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import type { AdminAvailability, AdminPage } from '@/api/admin/types'
import { isAdminAvailability, useAdminQuery } from '@/composables/useAdminQuery'
import AdminDataTable, { type AdminTableColumn } from './AdminDataTable.vue'
import AdminPageHeader from './AdminPageHeader.vue'
import AdminStatePanel from './AdminStatePanel.vue'

type PageLoader = (params: { page: number; page_size: number }, signal: AbortSignal) => Promise<AdminPage<unknown> | AdminAvailability<AdminPage<unknown>>>

const props = withDefaults(defineProps<{
  title: string
  eyebrow?: string
  description?: string
  emptyTitle?: string
  columns: AdminTableColumn[]
  loader: PageLoader
  queryKey?: string
}>(), { eyebrow: '运营数据', description: '', emptyTitle: '暂无可展示的数据', queryKey: '' })

defineEmits<{ 'row-click': [row: Record<string, unknown>] }>()
const page = ref(1)
const pageSize = ref(20)
const { value, state, message, reload } = useAdminQuery((signal) => props.loader({ page: page.value, page_size: pageSize.value }, signal))
const pageData = computed<AdminPage<unknown>>(() => {
  if (!value.value) return { items: [], page: page.value, page_size: pageSize.value, total: 0 }
  const raw = isAdminAvailability<AdminPage<unknown>>(value.value) ? value.value.data : value.value
  return raw || { items: [], page: page.value, page_size: pageSize.value, total: 0 }
})
const rows = computed(() => pageData.value.items.map((item) => {
  if (item && typeof item === 'object') return item as Record<string, unknown>
  return {}
}))

watch([page, pageSize], () => { void reload() })
watch(() => props.queryKey, () => { page.value = 1; void reload() })
onMounted(() => { void reload() })
</script>

<style scoped lang="scss">
.filter-bar { display:flex; align-items:center; flex-wrap:wrap; gap:10px; min-height:54px; padding:10px 14px; margin-bottom:14px; border:1px solid #dce6f1; border-radius:12px; background:#fff; }.pager-row { display:flex; justify-content:space-between; align-items:center; min-height:56px; padding:0 4px; color:#6c7d91; font-size:12px; }
</style>
