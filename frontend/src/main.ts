import { createApp } from 'vue'
import { createPinia } from 'pinia'
import {
  ElAlert, ElButton, ElDescriptions, ElEmpty, ElInput, ElLoading, ElMenu,
  ElPagination, ElRadio, ElSelect, ElTable, ElTag,
} from 'element-plus'
import 'element-plus/dist/index.css'
import './styles.css'
import App from './App.vue'
import router from './router'
import { useAuthStore } from './stores/auth'

const pinia = createPinia()
const app = createApp(App).use(pinia)
window.addEventListener('ev-session-expired', () => {
  useAuthStore(pinia).logout()
  const current = router.currentRoute.value
  if (!current.meta.public) {
    void router.replace({ path: '/login', query: { redirect: current.fullPath } })
  }
})
for (const component of [
  ElAlert, ElButton, ElDescriptions, ElEmpty, ElInput, ElLoading, ElMenu,
  ElPagination, ElRadio, ElSelect, ElTable, ElTag,
]) {
  app.use(component)
}
app.use(router).mount('#app')
