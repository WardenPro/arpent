import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import {
  api,
  ApiError,
  done,
  setCsrfToken,
  unwrap,
  type Favorite,
  type FavoritePatch,
  type ListingCard,
  type Me,
  type SavedListing,
  type SavedSearch,
} from './client'

const ME = ['me'] as const
const FAVORITES = ['me', 'favorites'] as const
const RECENT = ['me', 'recent'] as const
const SEARCHES = ['me', 'searches'] as const

const meQuery = {
  queryKey: ME,
  queryFn: async (): Promise<Me | null> => {
    try {
      const me = await unwrap(api.GET('/api/v1/me'))
      setCsrfToken(me.csrf_token)
      return me
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return null
      throw e
    }
  },
  staleTime: Infinity,
}

/** The signed-in user, `null` when signed out (a 401 is an answer, not an error). */
export function useMe() {
  return useQuery(meQuery)
}

/** The same, as the session already knows it: asks nothing, undefined until then. */
export function useKnownMe(): Me | null | undefined {
  return useQuery({ ...meQuery, enabled: false }).data
}

/**
 * Forget every cached answer but the `me` query itself: its observer (the
 * auth gate) must keep watching the same query, which `clear()` would remove
 * from under it — the page would then never notice the login.
 */
function forgetUserData(client: QueryClient) {
  client.removeQueries({ predicate: (q) => !(q.queryKey.length === 1 && q.queryKey[0] === 'me') })
}

/** After a login or a registration: this user, and nothing cached from before. */
function signedIn(client: QueryClient, me: Me) {
  setCsrfToken(me.csrf_token)
  forgetUserData(client)
  client.setQueryData(ME, me)
}

export function useLogin() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: { email: string; password: string }) =>
      unwrap(api.POST('/api/v1/auth/login', { body })),
    onSuccess: (me) => signedIn(client, me),
  })
}

export function useRegister() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: { token: string; email: string; name: string; password: string }) =>
      unwrap(api.POST('/api/v1/auth/register', { body })),
    onSuccess: (me) => signedIn(client, me),
  })
}

export function useLogout() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async () => {
      await api.POST('/api/v1/auth/logout')
    },
    onSettled: () => {
      setCsrfToken('')
      forgetUserData(client)
      client.setQueryData(ME, null)
    },
  })
}

export function useInvite(token: string) {
  return useQuery({
    queryKey: ['invite', token],
    queryFn: () => unwrap(api.GET('/api/v1/auth/invite/{token}', { params: { path: { token } } })),
    retry: false,
  })
}

export function useCreateInvite() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (email: string | null) =>
      unwrap(api.POST('/api/v1/admin/invites', { body: { email, days: 7 } })),
    onSuccess: () => void client.invalidateQueries({ queryKey: ['admin', 'invites'] }),
  })
}

/** `/reinitialiser/:token` — whose password the link resets. */
export function useReset(token: string) {
  return useQuery({
    queryKey: ['reset', token],
    queryFn: () => unwrap(api.GET('/api/v1/auth/reset/{token}', { params: { path: { token } } })),
    retry: false,
  })
}

/** Sets the new password and signs in with it (every other session ended). */
export function useApplyReset() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: { token: string; password: string }) =>
      unwrap(api.POST('/api/v1/auth/reset', { body })),
    onSuccess: (me) => signedIn(client, me),
  })
}

export function useChangePassword() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: { current_password: string; new_password: string }) =>
      done(api.POST('/api/v1/me/password', { body })),
    // The other sessions are gone: the list must say so.
    onSuccess: () => void client.invalidateQueries({ queryKey: SESSIONS }),
  })
}

const SESSIONS = ['me', 'sessions'] as const

export function useSessions() {
  return useQuery({ queryKey: SESSIONS, queryFn: () => unwrap(api.GET('/api/v1/me/sessions')) })
}

export function useRevokeSession() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      done(
        api.DELETE('/api/v1/me/sessions/{session_id}', { params: { path: { session_id: id } } }),
      ),
    onSuccess: () => void client.invalidateQueries({ queryKey: SESSIONS }),
  })
}

/** « Votre mois » : refreshed after each answer (see useChatStream). */
export function useMonth() {
  return useQuery({
    queryKey: ['me', 'month'],
    queryFn: () => unwrap(api.GET('/api/v1/me/month')),
  })
}

export function snapshot(card: ListingCard): SavedListing {
  const image = card.images.find((u) => u.startsWith('https://')) ?? null
  return {
    id: card.id,
    title: card.title?.slice(0, 200) ?? null,
    price: card.price ?? null,
    kind:
      card.kind === 'for_sale' || card.kind === 'for_rent' || card.kind === 'car'
        ? card.kind
        : null,
    image,
    city: card.city?.slice(0, 100) ?? null,
  }
}

/** What was kept when the heart was pressed, as a card: for an ad the server no longer has. */
export function cardOf(saved: Favorite): ListingCard {
  return {
    ...saved,
    // The price of the day it was kept only when nothing newer is known.
    price: saved.price_now ?? saved.price,
    // Stryker disable next-line StringLiteral: no page shows the site of a kept ad
    site: '',
    images: saved.image ? [saved.image] : [],
    // The snapshot has no description: the ad's own title says the most.
    excerpt: saved.title ?? '',
    is_new: false,
  }
}

/**
 * Writes to the favourites go one at a time, in the order they were made: a
 * note typed right after the heart waits for the favourite to exist, and the
 * last text typed is the last one written.
 */
// Stryker disable next-line StringLiteral: any id does, only these writes share it
const FAVORITE_WRITES = { id: 'favorites' }
/** A tracking save under way, by ad: the heart looks for one before it deletes. */
export const trackingKey = (id: string) => ['favorite', id, 'track'] as const

/** For what must show the account as it is now, not as last read (`ActionBlockView`). */
interface Reread {
  refetchOnMount?: 'always'
}

export function useFavorites(options: Reread = {}) {
  return useQuery({
    ...options,
    queryKey: FAVORITES,
    queryFn: () => unwrap(api.GET('/api/v1/me/favorites')),
  })
}

/** What a favourite keeps: of an ad, or as it was already kept. */
const kept = (card: ListingCard | SavedListing) => ('images' in card ? snapshot(card) : card)

/** Heart on/off, drawn at once and rolled back if the server refuses. */
export function useToggleFavorite() {
  const client = useQueryClient()
  return useMutation({
    scope: FAVORITE_WRITES,
    mutationFn: async ({ card, on }: { card: ListingCard | SavedListing; on: boolean }) => {
      const path = { params: { path: { listing_id: card.id } } }
      const res = on
        ? await api.PUT('/api/v1/me/favorites/{listing_id}', { ...path, body: kept(card) })
        : await api.DELETE('/api/v1/me/favorites/{listing_id}', path)
      if (!res.response.ok) throw new ApiError(res.response.status, 'favori refusé')
    },
    onMutate: async ({ card, on }) => {
      await client.cancelQueries({ queryKey: FAVORITES })
      const before = client.getQueryData<Favorite[]>(FAVORITES)
      const rest = (before ?? []).filter((f) => f.id !== card.id)
      // As the server starts it: the first stage, nothing written.
      const fresh: Favorite = { ...kept(card), stage: 'to_review', note: '' }
      client.setQueryData<Favorite[]>(FAVORITES, on ? [fresh, ...rest] : rest)
      return { before }
    },
    onError: (_e, _v, ctx) => client.setQueryData(FAVORITES, ctx?.before),
    onSettled: () => client.invalidateQueries({ queryKey: FAVORITES }),
  })
}

const ALERTS = ['me', 'alerts'] as const

/** What is told by e-mail beyond the saved searches: the favourites' news. */
export function useAlertSettings() {
  return useQuery({ queryKey: ALERTS, queryFn: () => unwrap(api.GET('/api/v1/me/alerts')) })
}

export function useSetFavoritesEmail() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (on: boolean) =>
      unwrap(api.PUT('/api/v1/me/alerts', { body: { favorites_email: on } })),
    onSuccess: (saved) => client.setQueryData(ALERTS, saved),
  })
}

/**
 * Moves a favourite to a stage, or saves its note, its visit or its offer.
 * Nothing is drawn as saved before the server says so: only then does the
 * list change, and only in the fields sent.
 */
export function useTrackFavorite(id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationKey: trackingKey(id),
    scope: FAVORITE_WRITES,
    mutationFn: (body: FavoritePatch) =>
      unwrap(
        api.PATCH('/api/v1/me/favorites/{listing_id}', {
          params: { path: { listing_id: id } },
          body,
          // The last words typed still leave when the tab closes on them.
          keepalive: true,
        }),
      ),
    onSuccess: async (saved, body) => {
      // A list asked for before this save would bring the old text back.
      await client.cancelQueries({ queryKey: FAVORITES })
      const fresh = Object.fromEntries(
        Object.keys(body).map((k) => [k, saved[k as keyof FavoritePatch]]),
      )
      client.setQueryData<Favorite[]>(FAVORITES, (list) =>
        list?.map((f) => (f.id === id ? { ...f, ...fresh } : f)),
      )
    },
  })
}

export function useRecent() {
  return useQuery({ queryKey: RECENT, queryFn: () => unwrap(api.GET('/api/v1/me/recent')) })
}

export function useRecordView() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (card: ListingCard) =>
      api.PUT('/api/v1/me/recent/{listing_id}', {
        params: { path: { listing_id: card.id } },
        body: snapshot(card),
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: RECENT }),
  })
}

export function useClearRecent() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api.DELETE('/api/v1/me/recent'),
    onSuccess: () => client.setQueryData(RECENT, []),
  })
}

export function useSearches(options: Reread = {}) {
  return useQuery({
    ...options,
    queryKey: SEARCHES,
    queryFn: () => unwrap(api.GET('/api/v1/me/searches')),
  })
}

/** A name and the explorer's query, and what the dialog ticked of the veille IA. */
export type SaveSearchBody = Pick<
  SavedSearch,
  'name' | 'query' | 'watch' | 'alert_new' | 'alert_price_drop' | 'alert_email' | 'watch_every_h'
>

export function useSaveSearch() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: SaveSearchBody) => unwrap(api.POST('/api/v1/me/searches', { body })),
    onSuccess: (saved) =>
      client.setQueryData<SavedSearch[]>(SEARCHES, (list) => [saved, ...(list ?? [])]),
  })
}

export type AlertSwitches = Partial<
  Pick<SavedSearch, 'alert_new' | 'alert_price_drop' | 'alert_email' | 'watch' | 'watch_every_h'>
>

/** How often the veille IA runs a search live, as the dialog and the alerts list offer it. */
export const WATCH_EVERY: [SavedSearch['watch_every_h'], string][] = [
  [1, 'Toutes les heures'],
  [3, 'Toutes les 3 h'],
  [6, 'Toutes les 6 h'],
  [12, 'Toutes les 12 h'],
  [24, 'Une fois par jour'],
]

/** Turns a saved search's alerts on or off (the worker reads them, lot 9). */
export function useSetAlerts() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ id, body }: { id: string; body: AlertSwitches }) =>
      unwrap(
        api.PATCH('/api/v1/me/searches/{search_id}', {
          params: { path: { search_id: id } },
          body,
        }),
      ),
    onSuccess: (saved) =>
      client.setQueryData<SavedSearch[]>(SEARCHES, (list) =>
        (list ?? []).map((s) => (s.id === saved.id ? saved : s)),
      ),
  })
}

export function useDeleteSearch() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      done(api.DELETE('/api/v1/me/searches/{search_id}', { params: { path: { search_id: id } } })),
    onSuccess: (_, id) =>
      client.setQueryData<SavedSearch[]>(SEARCHES, (list) =>
        (list ?? []).filter((s) => s.id !== id),
      ),
  })
}

/** The assistant changed something on the account (`ActionBlock`): the sidebar,
 * the home page and the notifications page read these. */
export function accountChanged(client: QueryClient) {
  void client.invalidateQueries({ queryKey: FAVORITES })
  void client.invalidateQueries({ queryKey: SEARCHES })
}
