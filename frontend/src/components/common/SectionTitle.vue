<template>
  <div class="section-title">
    <h3 class="section-title-text">{{ title }}</h3>
    <slot name="extra" />
  </div>
</template>

<script setup lang="ts">
defineProps<{
  /** 区块标题 */
  title: string
}>()
</script>

<style scoped lang="scss">
.section-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--space-md);
}

.section-title-text {
  font-size: 20px;
  font-weight: 600;
  color: var(--text-primary);
}
</style>
