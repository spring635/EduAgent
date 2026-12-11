<template>
  <component
    :is="href ? 'a' : 'article'"
    class="popular-course-card"
    data-testid="popular-course-card"
    :href="href"
    :aria-label="href ? `前往${source}学习《${title}》` : undefined"
    :target="href ? '_blank' : undefined"
    :rel="href ? 'noopener noreferrer' : undefined"
  >
    <div
      class="popular-course-card__cover"
      aria-hidden="true"
      :style="coverStyle"
    >
      <el-icon><component :is="cover.icon" /></el-icon>
    </div>

    <div class="popular-course-card__content">
      <span class="popular-course-card__eyebrow">{{ eyebrowText }}</span>
      <h3>{{ title }}</h3>
      <p>{{ description }}</p>
      <div
        v-if="showMetrics"
        class="popular-course-card__metrics"
      >
        <span
          v-if="viewCount !== undefined"
          class="popular-course-card__metric"
          :title="`累计观看 ${viewCount} 次`"
        >
          <el-icon aria-hidden="true">
            <View />
          </el-icon>
          <span>{{ formatCount(viewCount) }}</span>
        </span>
        <span
          v-if="favoriteCount !== undefined"
          class="popular-course-card__metric"
          :title="`累计收藏 ${favoriteCount} 次`"
        >
          <el-icon aria-hidden="true">
            <Star />
          </el-icon>
          <span>{{ formatCount(favoriteCount) }}</span>
        </span>
        <span
          v-if="href"
          class="popular-course-card__goto"
        >前往学习<el-icon aria-hidden="true"><TopRight /></el-icon></span>
      </div>
    </div>
  </component>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { Star, TopRight, View } from '@element-plus/icons-vue'
import { resolveCourseCover } from '@/components/course/course-cover-presets'

const props = defineProps<{
  title: string
  description: string
  /** 课程在外部学习站点的地址；提供时整卡可点击并新标签页打开 */
  href?: string
  /** 课程来源站点名，如「哔哩哔哩」「菜鸟教程」，仅与 href 同时使用 */
  source?: string
  /** 封面主题键，决定图标与配色；未匹配时回退到默认书籍封面 */
  icon?: string
  viewCount?: number
  favoriteCount?: number
}>()

const eyebrowText = computed(() => (props.source ? `热门推荐 · ${props.source}` : '热门推荐'))
const showMetrics = computed(
  () => props.viewCount !== undefined || props.favoriteCount !== undefined || props.href !== undefined,
)

const cover = computed(() => resolveCourseCover(props.icon))
const coverStyle = computed(() => cover.value.style)

/**
 * 中文计数格式：≥10000 显示为 "1.2w"；1000-9999 带千分位；<1000 原样。
 */
function formatCount(n: number): string {
  if (!Number.isFinite(n) || n < 0) return '0'
  if (n >= 10000) {
    const v = (n / 10000).toFixed(1)
    return `${v.replace(/\.0$/, '')}w`
  }
  if (n >= 1000) return n.toLocaleString('zh-CN')
  return String(n)
}
</script>

<style scoped lang="scss">
.popular-course-card {
  display: grid;
  grid-template-columns: 108px minmax(0, 1fr);
  align-items: center;
  min-width: 0;
  height: 227px;
  gap: 22px;
  padding: 24px;
  color: inherit;
  text-align: left;
  text-decoration: none;
  cursor: pointer;
  border: 1px solid var(--ea-border);
  border-radius: var(--ea-radius-md);
  background: #fff;
  box-shadow: var(--ea-shadow-xs);
  transition: border-color 0.18s ease, box-shadow 0.18s ease, transform 0.18s ease;
}

.popular-course-card:hover {
  border-color: #c4d4f5;
  box-shadow: 0 10px 28px rgba(30, 64, 175, 0.08);
  transform: translateY(-2px);
}

.popular-course-card__cover {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 108px;
  height: 160px;
  color: #fff;
  font-size: 42px;
  border-radius: 10px;
}

.popular-course-card__content {
  min-width: 0;
}

.popular-course-card__eyebrow,
.popular-course-card__status {
  display: block;
  color: var(--ea-text-tertiary);
  font-size: 11px;
  line-height: 18px;
}

.popular-course-card h3 {
  margin: 9px 0 0;
  overflow: hidden;
  color: var(--ea-text-primary);
  font-size: 18px;
  font-weight: 650;
  line-height: 26px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.popular-course-card p {
  display: -webkit-box;
  min-height: 42px;
  margin: 8px 0 13px;
  overflow: hidden;
  color: var(--ea-text-secondary);
  font-size: 13px;
  line-height: 21px;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.popular-course-card__metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  min-height: 22px;
  color: var(--ea-text-secondary);
  font-size: 13px;
  font-weight: 500;
}

.popular-course-card__metric {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--ea-text-tertiary);
}

.popular-course-card__metric .el-icon {
  flex: 0 0 auto;
  font-size: 14px;
}

.popular-course-card__metric:nth-child(2) {
  color: #94a3b8;
}

.popular-course-card__metric:nth-child(2) .el-icon {
  color: #94a3b8;
}

.popular-course-card__goto {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: auto;
  color: #0754fe;
  font-weight: 600;
}

.popular-course-card__goto .el-icon {
  flex: 0 0 auto;
  font-size: 14px;
}

@media (max-width: 560px) {
  .popular-course-card {
    grid-template-columns: 86px minmax(0, 1fr);
    height: 190px;
    gap: 16px;
    padding: 18px;
  }

  .popular-course-card__cover {
    width: 86px;
    height: 132px;
  }
}
</style>
