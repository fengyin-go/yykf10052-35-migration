import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'
import CertificateMigrationView from '@/views/CertificateMigrationView.vue'
import RotationReviewView from '@/views/RotationReviewView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/certificate-migration', name: 'certificate-migration', component: CertificateMigrationView },
    { path: '/rotate-review', name: 'rotate-review', component: RotationReviewView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
