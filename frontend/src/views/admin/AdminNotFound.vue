<template>
  <section class="notice-page">
    <p>404 / ADMIN</p>
    <h2>未找到该管理端页面</h2>
    <span>请从左侧导航进入已开放的管理功能。</span>
    <el-button
      type="primary"
      @click="goDashboard"
    >
      返回总览
    </el-button>
  </section>
</template>

<script setup lang="ts">
import { useRouter } from 'vue-router'

const router = useRouter()
function goDashboard() { void router.push('/admin/dashboard') }
</script>

<style scoped lang="scss">
.notice-page{padding:52px;max-width:690px;border:1px solid #dce6f1;background:#fff}p{color:#3978c5;font-size:11px;font-weight:800;letter-spacing:.14em}h2{color:#1b3551}span{display:block;margin:12px 0 24px;color:#6f8094;line-height:1.7}
</style>
