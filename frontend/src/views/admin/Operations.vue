<template>
  <section>
    <AdminPageHeader
      title="运营指标"
      eyebrow="OBSERVABILITY, NOT ESTIMATION"
      description="仅按后端返回的真实窗口和数据来源绘制；空序列保持为空，不插值或补点。"
    >
      <template #actions>
        <el-select
          v-model="days"
          style="width:150px"
          @change="reload"
        >
          <el-option
            label="最近 30 天"
            :value="30"
          /><el-option
            label="最近 90 天"
            :value="90"
          /><el-option
            label="最近 365 天"
            :value="365"
          />
        </el-select>
      </template>
    </AdminPageHeader>
    <AdminStatePanel
      v-if="state !== 'ready'"
      :state="state"
      :message="message"
      @retry="reload"
    />
    <template v-else-if="operations">
      <div class="meta-line">
        <span>统计窗口：{{ operations.period?.start || '—' }} 至 {{ operations.period?.end || '—' }}</span><span>时区：{{ operations.timezone || '—' }}</span><span>数据范围：{{ operations.data_scope || '—' }}</span><span
          v-if="operations.includes_demo"
          class="demo"
        >含演示数据</span>
      </div><template v-if="operations.series?.length">
        <div class="series-grid">
          <article
            v-for="series in operations.series"
            :key="series.key"
          >
            <header><h3>{{ series.label }}</h3><AdminStatusTag :value="series.availability || 'available'" /></header><p v-if="series.scope">
              scope={{ series.scope }}
            </p><div
              v-if="series.points.length"
              class="points"
            >
              <div
                v-for="point in series.points"
                :key="point.date"
              >
                <span>{{ point.date }}</span><strong>{{ point.value ?? '—' }}</strong>
              </div>
            </div><p
              v-else
              class="empty-copy"
            >
              无真实数据点。
            </p><small v-if="series.reason_code">{{ series.reason_code }}</small>
          </article>
        </div><section class="source-distribution">
          <h3>内容来源分布</h3><p v-if="operations.generation_source_distribution?.length">
            <span
              v-for="item in operations.generation_source_distribution"
              :key="item.content_source"
            >{{ item.content_source }} · {{ item.count }}</span>
          </p><p
            v-else
            class="empty-copy"
          >
            当前窗口无真实内容来源记录。
          </p>
        </section>
      </template><AdminStatePanel
        v-else
        state="empty"
        empty-title="当前没有可展示的运营序列"
        @retry="reload"
      />
    </template>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { getAdminOperations } from '@/api/admin'
import type { AdminOperations } from '@/api/admin/types'
import { useAdminQuery } from '@/composables/useAdminQuery'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'
import AdminStatusTag from '@/components/admin/AdminStatusTag.vue'
const days = ref(30)
const { value: operations, state, message, reload } = useAdminQuery<AdminOperations>((signal) => getAdminOperations({ days: days.value }, { signal }))
onMounted(() => { void reload() })
</script>

<style scoped lang="scss">
.meta-line{display:flex;gap:18px;flex-wrap:wrap;padding:12px 14px;margin-bottom:16px;border:1px solid #dce6f1;background:#fff;color:#708196;font-size:12px}.demo{color:#9b6500;font-weight:700}.series-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.series-grid article,.source-distribution{padding:18px;border:1px solid #dce6f1;background:#fff}.series-grid header{display:flex;justify-content:space-between;gap:12px}.series-grid h3,.source-distribution h3{margin:0;color:#223d5b;font-size:15px}.series-grid p{margin:8px 0;color:#718197;font-size:12px}.points{max-height:240px;margin-top:14px;overflow-y:auto;border-top:1px solid #e9eff5}.points div{display:flex;justify-content:space-between;padding:9px 1px;border-bottom:1px solid #eef3f8;color:#697a8f;font-size:12px}.points strong{color:#254563}.empty-copy{padding:20px 0}.series-grid small{color:#9b6500;font-size:11px}.source-distribution{margin-top:16px}.source-distribution p{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 0}.source-distribution span{padding:6px 8px;border:1px solid #e4ebf2;background:#f8fafc;color:#536a82;font-size:12px}
</style>
