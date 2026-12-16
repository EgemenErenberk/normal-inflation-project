import useSWR from 'swr'
import { api } from '@/services'

export function useCategoryReference(enabled = true) {
  return useSWR(enabled ? 'category-reference' : null, () => api.getCategoryReference())
}
