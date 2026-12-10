import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { api, unwrap, type SearchFilters } from './client'

const PAGE_SIZE = 20

export function useListingsSearch(filters: SearchFilters, enabled = true) {
  return useInfiniteQuery({
    queryKey: ['listings', filters],
    enabled,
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

/**
 * One numbered page of the search: the column of the explorer's map view,
 * where « ‹ 1 2 … 7 › » goes straight to a page instead of appending it.
 */
export function useListingsPage(filters: SearchFilters, page: number) {
  return useQuery({
    queryKey: ['listings', 'page', filters, page],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/listings', {
          params: { query: { ...filters, page, page_size: PAGE_SIZE } },
        }),
      ),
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

/**
 * Around the ad: Géorisques, transport, schools, health and shops. Its own
 * query, so a slow Overpass holds this block and nothing else; the answer
 * moves over months, hence the long stale time.
 */
export function useEnvirons(id: string) {
  return useQuery({
    queryKey: ['listing', id, 'environs'],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/listings/{listing_id}/environs', {
          params: { path: { listing_id: id } },
        }),
      ),
    staleTime: 60 * 60_000,
  })
}

export function parseQuery(text: string) {
  return unwrap(api.GET('/api/v1/listings/parse', { params: { query: { text } } }))
}
