<template>
  <div class="admin-layout">
    <aside
      class="admin-sidebar"
      aria-label="管理端主导航"
    >
      <div class="sidebar-brand">
        <span
          class="brand-mark"
          aria-hidden="true"
        >EA</span>
        <div>
          <strong>EduAGent</strong>
          <small>证据运营控制台</small>
        </div>
      </div>

      <nav class="sidebar-nav">
        <router-link
          v-for="item in navItems"
          :key="item.path"
          :to="item.path"
          class="nav-item"
          :class="{ 'nav-item-active': activePath(item.path) }"
        >
          <el-icon><component :is="item.icon" /></el-icon>
          <span>{{ item.label }}</span>
        </router-link>
      </nav>

      <div class="sidebar-footnote">
        <span
          class="live-dot"
          aria-hidden="true"
        />
        <span>受控管理 · 写操作受审计</span>
      </div>
    </aside>

    <div class="admin-main">
      <header class="admin-header">
        <div>
          <p class="breadcrumb">
            ADMIN / {{ pageTitle }}
          </p>
          <h1>{{ pageTitle }}</h1>
        </div>
        <div class="header-actions">
          <el-button
            text
            class="user-link"
            @click="backToUser"
          >
            返回用户端
          </el-button>
          <el-dropdown trigger="click">
            <button
              class="account-trigger"
              type="button"
              aria-label="账户菜单"
            >
              <span class="account-initial">{{ accountInitial }}</span>
              <span>{{ userStore.userName || '系统管理员' }}</span>
              <el-icon><ArrowDown /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item disabled>
                  system_admin
                </el-dropdown-item>
                <el-dropdown-item
                  divided
                  @click="handleLogout"
                >
                  退出登录
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>

      <section
        class="formal-rail"
        :class="{ unavailable: formalUnavailable }"
        aria-live="polite"
      >
        <div class="rail-heading">
          <span class="rail-pin" />历史正式验收快照
        </div>
        <template v-if="formalGate">
          <AdminStatusTag :value="formalGate.overall_gate || formalGate.statuses?.PHASE4_6_EXIT_GATE" />
          <span
            v-for="key in gateKeys"
            :key="key"
            class="rail-status"
          >{{ key }}={{ formalGate.statuses?.[key] || 'UNAVAILABLE' }}</span>
          <span
            v-if="formalGate.run_id"
            class="rail-run"
          >{{ formalGate.run_id }} · 非实时</span>
        </template>
        <span
          v-else
          class="rail-status"
        >快照{{ formalUnavailable ? '不可用' : '加载中' }}，未以默认值替代。</span>
      </section>

      <main class="admin-content">
        <router-view />
      </main>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ArrowDown } from '@element-plus/icons-vue'
import { useRoute, useRouter } from 'vue-router'
import AdminStatusTag from '@/components/admin/AdminStatusTag.vue'
import { getAdminSystemStatus } from '@/api/admin'
import type { AdminFormalGateSnapshot } from '@/api/admin/types'
import { adminNavItems } from '@/config/navigation'
import { useUserStore } from '@/stores/user'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const navItems = adminNavItems
const formalGate = ref<AdminFormalGateSnapshot | null>(null)
const formalUnavailable = ref(false)
const gateKeys = ['GOAL_MODE', 'REAL_LLM', 'PHASE4_6_EXIT_GATE', 'TASK7_FORMAL_GATE']

const pageTitle = computed(() => String(route.meta.title || '管理端'))
const accountInitial = computed(() => (userStore.userName || '管').slice(0, 1).toUpperCase())

function activePath(path: string) {
  if (path === '/admin/dashboard') return route.path === path
  if (path === '/admin/agents') return route.path.startsWith('/admin/agents') || route.path.startsWith('/admin/agent-runs')
  return route.path === path || route.path.startsWith(`${path}/`)
}

async function loadFormalGate() {
  try {
    const status = await getAdminSystemStatus()
    formalGate.value = status.formal_gate || null
    formalUnavailable.value = !formalGate.value
  } catch {
    formalUnavailable.value = true
  }
}

function backToUser() { void router.push('/') }

async function handleLogout() {
  await userStore.logout()
  await router.replace({ name: 'AdminLogin' })
}

onMounted(() => { void loadFormalGate() })
</script>

<style scoped lang="scss">
.admin-layout { min-width:min(1280px,100%); min-height:100vh; display:flex; background:#f4f7fb; color:#10233e; font-family:var(--font-zh); }
.admin-sidebar { position:fixed; inset:0 auto 0 0; z-index:20; width:260px; display:flex; flex-direction:column; color:#dbe8f6; background:linear-gradient(180deg,#10233e 0%,#0c1a2f 58%,#091426 100%); box-shadow:8px 0 34px rgba(8,25,48,.12); }
.sidebar-brand { height:88px; display:flex; align-items:center; gap:11px; padding:0 21px; border-bottom:1px solid rgba(213,231,248,.12); }.brand-mark { width:34px; height:34px; display:grid; place-items:center; color:#fff; border:1px solid rgba(255,255,255,.35); background:#0058be; font-size:12px; font-weight:800; letter-spacing:.06em; }.sidebar-brand strong { display:block; color:#fff; font-size:16px; line-height:1.1; letter-spacing:.02em; }.sidebar-brand small { display:block; margin-top:4px; color:#8ea8c6; font-size:11px; letter-spacing:.08em; }
.sidebar-nav { flex:1; padding:16px 11px; overflow-y:auto; }.nav-item { display:flex; align-items:center; gap:11px; height:42px; margin:3px 0; padding:0 12px; border:1px solid transparent; color:#aebfd3; font-size:13px; font-weight:560; text-decoration:none; transition:background .18s ease,color .18s ease,border-color .18s ease; }.nav-item:hover { color:#fff; background:rgba(255,255,255,.065); }.nav-item-active { color:#fff; border-color:rgba(130,187,255,.28); background:linear-gradient(90deg,rgba(0,88,190,.56),rgba(0,88,190,.16)); box-shadow:inset 3px 0 #73b1ff; }.nav-item :deep(.el-icon) { font-size:17px; }
.sidebar-footnote { display:flex; align-items:center; gap:8px; padding:18px 22px; color:#8ba1bb; border-top:1px solid rgba(213,231,248,.1); font-size:11px; letter-spacing:.05em; }.live-dot { width:7px; height:7px; border-radius:50%; background:#4ab48c; box-shadow:0 0 0 4px rgba(74,180,140,.12); }
.admin-main { width:calc(100% - 260px); min-width:0; margin-left:260px; }.admin-header { position:sticky; top:0; z-index:12; height:74px; display:flex; align-items:center; justify-content:space-between; padding:0 32px; border-bottom:1px solid #dce6f1; background:rgba(255,255,255,.92); backdrop-filter:blur(14px); }.breadcrumb { margin:0 0 4px; color:#75869b; font-size:10px; font-weight:750; letter-spacing:.13em; }.admin-header h1 { margin:0; color:#132b47; font-size:17px; letter-spacing:-.02em; }.header-actions { display:flex; align-items:center; gap:16px; }.user-link { color:#386ca8; }.account-trigger { display:flex; align-items:center; gap:8px; min-height:34px; padding:0 0 0 5px; border:0; background:transparent; color:#243b57; font:inherit; font-size:13px; cursor:pointer; }.account-initial { width:28px; height:28px; display:grid; place-items:center; color:#fff; background:#315e93; border-radius:50%; font-size:12px; font-weight:700; }
.formal-rail { min-height:40px; display:flex; align-items:center; gap:10px; padding:0 32px; overflow:hidden; border-bottom:1px solid #e6edf4; color:#6a4c16; background:#fffaf0; font-size:11px; white-space:nowrap; }.formal-rail.unavailable { color:#6f7e91; background:#f7f9fc; }.rail-heading { display:flex; align-items:center; gap:7px; color:#354b66; font-weight:750; letter-spacing:.05em; }.rail-pin { width:7px; height:7px; background:#d18b14; border-radius:50%; }.rail-status { color:inherit; }.rail-run { margin-left:auto; color:#7d6e50; }.admin-content { width:100%; max-width:1440px; margin:0 auto; padding:30px 32px 46px; box-sizing:border-box; }
@media (prefers-reduced-motion: reduce) { *, *::before, *::after { transition:none !important; } }
</style>
