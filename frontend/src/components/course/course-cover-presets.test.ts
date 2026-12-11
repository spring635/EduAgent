import { describe, expect, it } from 'vitest'
import {
  DEFAULT_COVER,
  resolveCourseCover,
  resolveCourseCoverFor,
  resolveCourseIconKey,
} from './course-cover-presets'

describe('course-cover-presets', () => {
  it('resolves more specific themes before the generic RAG fallback', () => {
    expect(resolveCourseIconKey({ title: '向量数据库实战', tags: ['RAG'] })).toBe('vector-db')
    expect(resolveCourseIconKey({ title: 'MySQL 查询优化', topic: 'SQL' })).toBe('sql')
    expect(resolveCourseIconKey({ title: 'RAG后端开发实战' })).toBe('api')
    expect(resolveCourseIconKey({ title: 'RAG零基础入门' })).toBe('rag-chat')
  })

  it('matches across title, domain, topic and tags case-insensitively', () => {
    expect(resolveCourseIconKey({ title: '部署指南', tags: ['Docker'] })).toBe('docker')
    expect(resolveCourseIconKey({ domain: 'Agent', topic: 'LangGraph' })).toBe('graph')
    expect(resolveCourseIconKey({ title: 'Prompt Engineering 提示词' })).toBe('prompt')
  })

  it('returns null when no keyword matches', () => {
    expect(resolveCourseIconKey({ title: '一门无主题课程' })).toBeNull()
    expect(resolveCourseIconKey({})).toBeNull()
  })

  it('falls back to the default cover for unknown keys and unmatched courses', () => {
    expect(resolveCourseCover('unknown-key')).toBe(DEFAULT_COVER)
    expect(resolveCourseCover(undefined)).toBe(DEFAULT_COVER)
    expect(resolveCourseCoverFor({ title: '一门无主题课程' })).toBe(DEFAULT_COVER)
  })
})
