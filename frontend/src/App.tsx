import { lazy } from 'react'
import { BrowserRouter, Route, Routes } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { DateRangeProvider } from '@/context/DateRangeContext'
import { AppLayout } from '@/components/layout/AppLayout'
import { DashboardPage } from '@/pages/DashboardPage'
import { NotFoundPage } from '@/pages/NotFoundPage'

const CategoriesPage = lazy(() => import('@/pages/CategoriesPage').then((module) => ({ default: module.CategoriesPage })))
const PricesPage = lazy(() => import('@/pages/PricesPage').then((module) => ({ default: module.PricesPage })))
const SourcesPage = lazy(() => import('@/pages/SourcesPage').then((module) => ({ default: module.SourcesPage })))
const AboutPage = lazy(() => import('@/pages/AboutPage').then((module) => ({ default: module.AboutPage })))

export default function App() {
  return (
    <SWRConfig value={{ revalidateOnFocus: false, dedupingInterval: 60_000 }}>
      <BrowserRouter>
        <DateRangeProvider>
          <Routes>
            <Route element={<AppLayout />}>
              <Route index element={<DashboardPage />} />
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
