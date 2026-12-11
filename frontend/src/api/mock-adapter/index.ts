// 该目录仅用于后端未完成时的 service 层 mock fallback。
// Stage 12A 管理端走真实只读后端，不使用 admin mock adapter。

export * from './profile.mock-adapter'
export * from './generation.mock-adapter'
export * from './course.mock-adapter'
export * from './learning.mock-adapter'
