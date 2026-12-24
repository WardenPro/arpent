import { keepPreviousData, queryOptions, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import type { BudgetSettings } from '../lib/budget'
import { api, ApiError, unwrap, type SearchFilters, type SearchPage } from './client'

export const PAGE_SIZE = 20
/** Ads of a saved search the home page turns through, three at a time. */
const PREVIEW_SIZE = 12
/** The most `/listings/cards` answers at once (`cache_search.MAX_CARDS`). */
export const MAX_CARDS = 50
const MAX_NUMBERED_PAGE = 500
export function pageLimit(kind: SearchFilters['kind']) {
  return kind === 'car' ? MAX_NUMBERED_PAGE : Math.floor(2_147_483_647 / PAGE_SIZE) + 1
}

/** Ranked searches only sort a bounded pool. Beyond that pool the API returns empty pages. */
export function lastPage(result: SearchPage) {
  return Math.ceil((result.ranked_within ?? result.total) / result.page_size)
}

/** The server refuses this search as such (cars while they are switched off): asking again changes nothing. */
export function searchRefused(error: Error | null): boolean {
  return error instanceof ApiError && error.status === 409
}

/** What the explorer says of a search that failed; a refusal gives the server's own reason. */
export function searchError(error: Error | null): string {
  if (error && searchRefused(error))
    return error.message.charAt(0).toUpperCase() + error.message.slice(1)
  return error instanceof ApiError && error.status === 503
    ? 'Données indisponibles'
    : 'La recherche a échoué'
}

function fetchPage(filters: SearchFilters, page: number) {
  // Keep the numbered URL even when the API needs an offset for a deep property page.
  const cursor = page > MAX_NUMBERED_PAGE ? { offset: (page - 1) * PAGE_SIZE } : { page }
  return unwrap(
    api.GET('/api/v1/listings', {
      params: { query: { ...filters, ...cursor, page_size: PAGE_SIZE } },
    }),
  )
}

export function useListingsSearch(filters: SearchFilters, enabled = true) {
  return useInfiniteQuery({
    queryKey: ['listings', filters],
    enabled,
    queryFn: ({ pageParam }) => fetchPage(filters, pageParam),
    initialPageParam: 1,
    getNextPageParam: (last) =>
      last.page < Math.min(lastPage(last), pageLimit(filters.kind)) ? last.page + 1 : undefined,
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
    queryFn: () => fetchPage(filters, page),
    placeholderData: keepPreviousData,
  })
}

/** Whether a town's ads are read, as the explorer's `city` filter names it. */
export function useCityCoverage(city: string, kind: 'for_sale' | 'for_rent') {
  return useQuery({
    // Stryker disable next-line StringLiteral: a cache key only, and no other query has one of this shape
    queryKey: ['coverage', 'city', city, kind],
    queryFn: () =>
      unwrap(api.GET('/api/v1/listings/coverage', { params: { query: { city, kind } } })),
  })
}

/** The first ads of a saved search, and how many it finds (the home page). */
export function useListingsPreview(filters: SearchFilters) {
  return useQuery({
    // Stryker disable next-line StringLiteral: only has to differ from the keys of the other queries
    queryKey: ['listings', 'preview', filters],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/listings', {
          params: { query: { ...filters, page: 1, page_size: PREVIEW_SIZE } },
        }),
      ),
    staleTime: 60_000,
  })
}

/**
 * The cards of these favourites, asked `MAX_CARDS` at a time. Those already
 * there stay while the list changes, so un-hearting one never blanks the rest.
 */
export function useFavoriteCards(ids: string[]) {
  return useQuery({
    // Stryker disable next-line StringLiteral: only has to differ from the keys of the other queries
    queryKey: ['cards', ids],
    enabled: ids.length > 0,
    queryFn: async () => {
      const calls = Array.from({ length: Math.ceil(ids.length / MAX_CARDS) }, (_, i) => {
        const query = { ids: ids.slice(i * MAX_CARDS, (i + 1) * MAX_CARDS) }
        return unwrap(api.GET('/api/v1/listings/cards', { params: { query } }))
      })
      return (await Promise.all(calls)).flat()
    },
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  })
}

/** One ad's page, as a query: alone (`useListing`), or one per ad compared. */
export function listingQuery(id: string) {
  return queryOptions({
    queryKey: ['listing', id],
    queryFn: () =>
      unwrap(api.GET('/api/v1/listings/{listing_id}', { params: { path: { listing_id: id } } })),
  })
}

export function useListing(id: string) {
  return useQuery(listingQuery(id))
}

/**
 * Around the ad: Géorisques, transport, schools, health and shops. Its own
 * query, so a slow source holds this block and nothing else; the answer
 * moves over months, hence the long stale time.
 */
export function environsQuery(id: string) {
  return queryOptions({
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

export function useEnvirons(id: string) {
  return useQuery(environsQuery(id))
}

/**
 * What the ad costs to finance, computed by the server with the assistant's
 * own rules. A setting left `null` is not sent: the server then uses its
 * default and says which. A rental has no settings.
 */
export function budgetQuery(id: string, settings?: BudgetSettings, newBuild = false) {
  return queryOptions({
    queryKey: ['listing', id, 'budget', settings, newBuild],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/listings/{listing_id}/budget', {
          params: {
            path: { listing_id: id },
            query: {
              down_payment: settings?.downPayment ?? undefined,
              years: settings?.years ?? undefined,
              rate_pct: settings?.ratePct ?? undefined,
              new_build: newBuild || undefined,
            },
          },
        }),
      ),
  })
}

/** While new settings load, the figures of the same ad stay on screen; never those of another ad. */
export function useListingBudget(id: string, settings?: BudgetSettings, newBuild = false) {
  return useQuery({
    ...budgetQuery(id, settings, newBuild),
    placeholderData: (previous) => (previous?.listing_id === id ? previous : undefined),
  })
}

/**
 * How much to offer for the ad, computed by the server with the assistant's
 * own rules. `works` is the reader's amount, not sent when there is none. As
 * for the budget, the figures of the same ad stay while a new amount loads.
 */
export function useListingOffer(id: string, works: number | null) {
  return useQuery({
    queryKey: ['listing', id, 'offer', works],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/listings/{listing_id}/offer', {
          params: { path: { listing_id: id }, query: { works: works ?? undefined } },
        }),
      ),
    placeholderData: (previous) => (previous?.listing_id === id ? previous : undefined),
  })
}

export function parseQuery(text: string) {
  return unwrap(api.GET('/api/v1/listings/parse', { params: { query: { text } } }))
}
