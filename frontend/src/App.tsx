import { lazy } from 'react'
import { BrowserRouter, Route, Routes } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { DateRangeProvider } from '@/context/DateRangeContext'
import { AppLayout } from '@/components/layout/AppLayout'
import { env } from '@/config/env'
import { PublicHomepage } from '@/pages/PublicHomepage'
import { NotFoundPage } from '@/pages/NotFoundPage'

const CategoriesPage = lazy(() => import('@/pages/CategoriesPage').then((module) => ({ default: module.CategoriesPage })))
const PricesPage = lazy(() => import('@/pages/PricesPage').then((module) => ({ default: module.PricesPage })))
const SourcesPage = lazy(() => import('@/pages/SourcesPage').then((module) => ({ default: module.SourcesPage })))
const AboutPage = lazy(() => import('@/pages/AboutPage').then((module) => ({ default: module.AboutPage })))
const DashboardPage = lazy(() => import('@/pages/DashboardPage').then((module) => ({ default: module.DashboardPage })))
const ExplorerPage = lazy(() => import('@/pages/ExplorerPage').then((module) => ({ default: module.ExplorerPage })))
const PreliminaryDashboard = lazy(() => import('@/components/dashboard/PreliminaryDashboard')
  .then((module) => ({ default: module.PreliminaryDashboard })))

export default function App() {
  return (
    <SWRConfig value={{ revalidateOnFocus: false, dedupingInterval: 60_000 }}>
      <BrowserRouter>
        <DateRangeProvider>
          <Routes>
            <Route element={<AppLayout />}>
              <Route index element={env.preliminaryDashboard ? <PublicHomepage /> : <DashboardPage />} />
              {env.preliminaryDashboard && <Route path="kesfet/:code?" element={<ExplorerPage />} />}
              {env.preliminaryDashboard && <Route path="arastirma" element={<PreliminaryDashboard />} />}
              <Route path="kategoriler" element={<CategoriesPage />} />
              <Route path="kategoriler/:code" element={<CategoriesPage />} />
              <Route path="fiyatlar" element={<PricesPage />} />
              <Route path="kaynaklar" element={<SourcesPage />} />
              <Route path="hakkinda" element={<AboutPage />} />
              <Route path="*" element={<NotFoundPage />} />
            </Route>
          </Routes>
        </DateRangeProvider>
      </BrowserRouter>
    </SWRConfig>
  )
}
