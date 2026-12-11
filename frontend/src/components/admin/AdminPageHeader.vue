<template>
  <header class="admin-page-header">
    <div>
      <p
        v-if="eyebrow"
        class="eyebrow"
      >
        {{ eyebrow }}
      </p>
      <h2>{{ title }}</h2>
      <p
        v-if="description"
        class="description"
      >
        {{ description }}
      </p>
    </div>
    <div
      v-if="$slots.actions"
      class="actions"
    >
      <slot name="actions" />
    </div>
  </header>
</template>

<script setup lang="ts">
defineProps<{ title: string; eyebrow?: string; description?: string }>()
</script>

<style scoped lang="scss">
.admin-page-header { display:flex; gap:24px; justify-content:space-between; align-items:flex-end; margin-bottom:22px; }
.eyebrow { margin:0 0 6px; font-size:12px; font-weight:700; letter-spacing:.14em; color:#3978c5; text-transform:uppercase; }
h2 { margin:0; color:#10233e; font-size:28px; line-height:1.2; letter-spacing:-.025em; }
.description { margin:8px 0 0; color:#66758a; font-size:14px; line-height:1.65; max-width:760px; }
.actions { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
</style>
