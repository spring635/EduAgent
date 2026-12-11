<template>
  <section>
    <AdminPageHeader
      title="固定权限"
      eyebrow="NO DYNAMIC RBAC IN V1"
      description="角色值固定为 admin 与 user；system_admin 是管理端规范名称和界面显示，不是额外持久化角色。"
    />
    <AdminStatePanel
      v-if="state !== 'ready'"
      :state="state"
      :message="message"
      @retry="reload"
    />
    <div
      v-else
      class="role-grid"
    >
      <article
        v-for="role in roles"
        :key="role.role_key"
      >
        <header><div><p>{{ role.role_key }}</p><h3>{{ role.display_name }}</h3><span>{{ role.description || '—' }}</span></div><AdminStatusTag :value="role.editable ? 'editable' : 'fixed'" /></header><ul>
          <li
            v-for="permission in role.permissions"
            :key="permission"
          >
            {{ permission }}
          </li>
        </ul><footer>创建、删除、编辑角色和动态权限分配未开放。</footer>
      </article>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { getAdminRoles } from '@/api/admin'
import type { AdminAvailability, AdminRole } from '@/api/admin/types'
import { isAdminAvailability, useAdminQuery } from '@/composables/useAdminQuery'
import AdminPageHeader from '@/components/admin/AdminPageHeader.vue'
import AdminStatePanel from '@/components/admin/AdminStatePanel.vue'
import AdminStatusTag from '@/components/admin/AdminStatusTag.vue'
const { value, state, message, reload } = useAdminQuery<AdminAvailability<AdminRole[]>>((signal) => getAdminRoles({ signal }))
const roles = computed(() => isAdminAvailability<AdminRole[]>(value.value) ? value.value.data || [] : [])
onMounted(() => { void reload() })
</script>

<style scoped lang="scss">
.role-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}.role-grid article{padding:22px;border-top:3px solid #0058be;background:#fff;box-shadow:0 7px 22px rgba(28,56,93,.05)}.role-grid header{display:flex;justify-content:space-between;gap:14px}.role-grid p{margin:0;color:#748499;font-size:11px;letter-spacing:.06em}.role-grid h3{margin:7px 0;color:#203b58}.role-grid span{color:#748499;font-size:13px}.role-grid ul{display:grid;grid-template-columns:1fr 1fr;gap:7px;margin:20px 0;padding:0;list-style:none}.role-grid li{padding:8px;background:#f6f9fc;color:#456079;font-size:12px;word-break:break-word}.role-grid footer{padding-top:14px;border-top:1px solid #e7edf4;color:#7a899c;font-size:12px}
</style>
