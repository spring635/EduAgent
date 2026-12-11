// 兼容历史 `@/api/admin` 导入。首期管理端的实现位于 `api/admin/`，
// 仅暴露已由后端管理域支持的安全投影接口。
export * from './admin/index'
export * from './admin/types'
