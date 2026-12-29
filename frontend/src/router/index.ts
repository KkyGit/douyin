import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'

const routes: RouteRecordRaw[] = [
  { path: '/',            name: 'dashboard', component: () => import('@/views/Dashboard.vue') },
  { path: '/config',      name: 'config',    component: () => import('@/views/Config.vue') },
  { path: '/monitor',     name: 'monitor',   component: () => import('@/views/Monitor.vue') },
  { path: '/logs',        name: 'logs',      component: () => import('@/views/Logs.vue') },
  { path: '/report',      name: 'report',    component: () => import('@/views/Report.vue') },
  { path: '/history',     name: 'history',   component: () => import('@/views/History.vue') },
  { path: '/settings',    name: 'settings',  component: () => import('@/views/Settings.vue') },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export default createRouter({
  history: createWebHistory(),
  routes,
})
