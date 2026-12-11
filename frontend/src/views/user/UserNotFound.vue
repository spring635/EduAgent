<template><div class="user-not-found"><ContentCard><EmptyState title="页面不存在" description="你访问的用户端页面不存在、已移动，或链接地址不正确。"><template #action><ActionButton type="primary" @click="router.push('/')">返回首页</ActionButton><ActionButton type="ghost" @click="router.back()">返回上一页</ActionButton></template></EmptyState></ContentCard></div></template>
<script setup lang="ts">
import { useRouter } from 'vue-router'
import { ActionButton, ContentCard, EmptyState } from '@/components/common'

const router = useRouter()
</script>
<style scoped>.user-not-found{display:grid;place-items:center;min-height:calc(100vh - 72px);padding:28px; background:var(--user-page-gradient)}.user-not-found :deep(.content-card){width:min(100%,620px)}</style>
