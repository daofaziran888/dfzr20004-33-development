import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import FuelPendingView from '@/views/FuelPendingView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/fuel_pending', name: 'fuel_pending', component: FuelPendingView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
