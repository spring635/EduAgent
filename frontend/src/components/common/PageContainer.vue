<template>
  <div class="page-container" :class="[`page-container--${variant}`]">
    <slot />
  </div>
</template>

<script setup lang="ts">
withDefaults(defineProps<{
  /** 变体：user=用户端最大宽度，admin=管理端最大宽度，full=全宽 */
  variant?: 'user' | 'admin' | 'full'
}>(), {
  variant: 'user',
})
</script>

<style scoped lang="scss">
.page-container {
  width: 100%;
  margin: 0 auto;
}

.page-container--user {
  max-width: var(--content-max-width);
}

.page-container--admin {
  max-width: var(--content-max-width-admin);
}

.page-container--full {
  max-width: none;
}
</style>
