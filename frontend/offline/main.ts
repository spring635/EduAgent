/**
 * EduAGent 离线课程包入口（14A）。
 * 读取 index.html 中 #course-data 内联 JSON（由后端注入），
 * 在无网络环境下渲染场景与 Typed Block。不发起任何 HTTP 请求。
 */
import { createApp } from 'vue'
import OfflinePlayer from './OfflinePlayer.vue'

function readCourseData(): unknown {
  const el = document.getElementById('course-data')
  if (!el || !el.textContent) return null
  try {
    return JSON.parse(el.textContent)
  } catch {
    return null
  }
}

createApp(OfflinePlayer, { courseData: readCourseData() }).mount('#app')
