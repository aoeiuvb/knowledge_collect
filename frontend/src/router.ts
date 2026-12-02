import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'dashboard', component: () => import('@/views/DashboardView.vue'), meta: { title: '总览', icon: 'dashboard' } },
    { path: '/tasks', name: 'tasks', component: () => import('@/views/TasksView.vue'), meta: { title: '采集任务' } },
    { path: '/sources', redirect: '/tasks' },
    { path: '/prompts', redirect: '/tasks' },
    { path: '/runs', name: 'runs', component: () => import('@/views/RunsView.vue'), meta: { title: '运行记录' } },
    { path: '/library', name: 'library', component: () => import('@/views/LibraryView.vue'), meta: { title: '知识库' } },
    { path: '/documents/:id', name: 'document', component: () => import('@/views/DocumentView.vue'), meta: { title: '文档阅读', standalone: true } },
    { path: '/settings', name: 'settings', component: () => import('@/views/SettingsView.vue'), meta: { title: '设置' } },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

router.afterEach((to) => {
  document.title = `${(to.meta.title as string) || ''} · 知识采集`
})

export default router
