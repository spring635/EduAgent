import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import zhCn from 'element-plus/es/locale/lang/zh-cn'

import App from './App.vue'
import router from './router'
import { setPiniaInstance } from './router/guards'

import '@/styles/variables.scss'
import '@/styles/eduagent-tokens.scss'
import '@/styles/reset.scss'
import '@/styles/common.scss'
import '@/styles/tailwind.css'

const app = createApp(App)
const pinia = createPinia()

app.use(pinia)
app.use(router)
app.use(ElementPlus, { locale: zhCn })

// 注入 Pinia 实例到路由守卫，供 useUserStore 使用
setPiniaInstance(pinia)

app.mount('#app')
