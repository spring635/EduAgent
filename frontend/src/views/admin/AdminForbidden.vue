<template>
  <main class="access-page">
    <section>
      <p>403 / ADMIN</p><h1>此账户无管理端访问权限</h1><span>登录状态已保留；如需权限，请联系系统管理员。</span><div>
        <el-button
          type="primary"
          @click="goUser"
        >
          返回用户端
        </el-button><el-button @click="logout">
          退出登录
        </el-button>
      </div>
    </section>
  </main>
</template>
<script setup lang="ts">
import { useRouter } from 'vue-router'
import { useUserStore } from '@/stores/user'
const router = useRouter(); const userStore = useUserStore()
function goUser() { void router.push('/') }
async function logout() { await userStore.logout(); await router.replace('/admin/login') }
</script>
<style scoped lang="scss">.access-page{min-height:100vh;display:grid;place-items:center;padding:24px;background:#f4f7fb}.access-page section{width:min(520px,100%);padding:42px;border-top:4px solid #ba1a1a;background:#fff;box-shadow:0 18px 52px rgba(24,45,70,.1)}p{margin:0 0 10px;color:#ba1a1a;font-size:12px;font-weight:800;letter-spacing:.14em}h1{margin:0;color:#132b47;font-size:28px}span{display:block;margin:16px 0 26px;color:#65758b;line-height:1.65}.access-page div{display:flex;gap:10px}</style>
