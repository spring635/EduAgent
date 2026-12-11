<template>
  <section class="notice-page">
    <p>FIRST RELEASE / UNAVAILABLE</p>
    <h2>此管理能力尚未在首期开放</h2>
    <span>系统不会以未实现的接口、演示数据或占位操作替代真实能力。</span>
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
.notice-page{padding:52px;max-width:690px;border:1px solid #dce6f1;background:#fff}p{color:#9b6500;font-size:11px;font-weight:800;letter-spacing:.14em}h2{color:#1b3551}span{display:block;margin:12px 0 24px;color:#6f8094;line-height:1.7}
</style>
