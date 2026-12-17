import useSWR from 'swr'
import { readCategoryReference } from '@/services/liveInflation'

export function useCategoryReference(enabled = true) {
  return useSWR(enabled ? 'category-reference' : null, () => readCategoryReference())
}
