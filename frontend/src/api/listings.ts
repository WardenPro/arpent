import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { api, unwrap, type SearchFilters } from './client'

const PAGE_SIZE = 20

export function useListingsSearch(filters: SearchFilters) {
  return useInfiniteQuery({
    queryKey: ['listings', filters],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/listings', {
          params: { query: { ...filters, page: pageParam, page_size: PAGE_SIZE } },
        }),
      ),
    initialPageParam: 1,
    getNextPageParam: (last) =>
      last.page * last.page_size < last.total && last.page < 500 ? last.page + 1 : undefined,
    // Keeps the old results on screen while a new filter loads, instead of
    // flashing skeletons on every chip removal.
    placeholderData: keepPreviousData,
  })
}

export function useListing(id: string) {
  return useQuery({
    queryKey: ['listing', id],
    queryFn: () =>
      unwrap(api.GET('/api/v1/listings/{listing_id}', { params: { path: { listing_id: id } } })),
  })
}

export function parseQuery(text: string) {
  return unwrap(api.GET('/api/v1/listings/parse', { params: { query: { text } } }))
}
