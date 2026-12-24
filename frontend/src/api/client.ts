import createClient from 'openapi-fetch'
import type { components, operations, paths } from './schema'

/**
 * The typed client of `/api/v1/*`. `schema.d.ts` is generated from the
 * OpenAPI snapshot the backend contract test keeps (`npm run gen:api`), and
 * CI fails when the two drift — so a renamed field breaks the build here,
 * not the page in production.
 */
export const api = createClient<paths>({
  baseUrl: globalThis.location?.origin ?? '',
  // Resolved at call time, not captured at import: tests stub `fetch`.
  fetch: (request: Request) => globalThis.fetch(request),
  credentials: 'same-origin',
})

const UNSAFE = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])
let csrfToken = ''

/** Set from `/api/v1/me` or the login answer; echoed on every write (api/auth.py). */
export function setCsrfToken(token: string) {
  csrfToken = token
}

/** For the requests that bypass openapi-fetch (the chat's SSE stream). */
export function getCsrfToken(): string {
  return csrfToken
}

api.use({
  onRequest({ request }) {
    if (csrfToken && UNSAFE.has(request.method)) request.headers.set('X-CSRF-Token', csrfToken)
    return request
  },
})

type Schemas = components['schemas']
export type ListingCard = Schemas['ListingCard']
export type ListingFull = Schemas['ListingFull']
export type ListingDetail = Schemas['ListingDetail']
export type RentMarket = Schemas['RentMarket']
export type PriceTrend = Schemas['PriceTrend']
export type Environs = Schemas['Environs']
export type ListingBudget = Schemas['ListingBudget']
export type PurchaseBudget = Schemas['PurchaseBudget']
export type RentBudget = Schemas['RentBudget']
export type ListingOffer = Schemas['ListingOffer']
export type OfferAdvice = Schemas['OfferAdvice']
export type OfferLine = Schemas['OfferLine']
export type RiskLine = Schemas['RiskLine']
export type NearbyCategory = Schemas['NearbyCategory']
export type SearchPage = Schemas['SearchPage']
export type Chip = Schemas['Chip']
export type Me = Schemas['Me']
export type Plan = Schemas['Plan']
export type SavedListing = Schemas['SavedListing']
export type Favorite = Schemas['FavoriteOut']
export type FavoritePatch = Schemas['FavoritePatch']
export type FavoriteStage = Favorite['stage']
export type SavedSearch = Schemas['SavedSearchOut']
export type Chat = Schemas['ChatOut']
export type ChatDetail = Schemas['ChatDetail']
export type ChatMessage = Schemas['ChatMessageOut']
export type PendingAnswer = Schemas['PendingOut']
export type ModelOut = Schemas['ModelOut']
export type ToolUse = Schemas['ToolUse']
/** A specialist the general agent asked, with the question and the tools it ran. */
export type Consulted = Schemas['Consulted']
export type DocumentOut = Schemas['DocumentOut']
export type DocumentPatch = Schemas['DocumentPatch']
export type DocumentCategory = DocumentOut['category']
export type DocumentRef = Schemas['DocumentRef']
export type SearchCriteria = Schemas['SearchCriteria']
export type Profile = Schemas['ProfileOut']
export type Notification = Schemas['NotificationOut']
export type Month = Schemas['MonthOut']
export type AdminUser = Schemas['UserOut']
export type UserPatch = Schemas['UserPatch']
export type SessionOut = Schemas['SessionOut']
export type ServiceStatus = Schemas['ServiceStatus']
export type PriceWatch = Schemas['PriceWatchStatus']
export type BrightDataStatus = Schemas['BrightDataStatus']
export type BrightDataField = Schemas['BrightDataField']
export type SpendLine = Schemas['SpendLine']
export type RunSpend = Schemas['RunSpend']
export type BrightDataIn = Schemas['BrightDataIn']
export type BrightDataKind = Schemas['BrightDataTestIn']['kind']
export type SearchFilters = NonNullable<
  operations['search_listings_api_v1_listings_get']['parameters']['query']
>

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

/** The API said no (gone, not allowed, not valid): asking again changes nothing, while a
 * network or a server that failed may answer the next time. */
export function isRefusal(error: unknown): error is ApiError {
  return error instanceof ApiError && error.status < 500
}

interface Result<T> {
  data?: T
  error?: unknown
  response: Response
}

/** openapi-fetch result → the data, or an `ApiError` carrying the API's `detail`. */
export async function unwrap<T>(call: Promise<Result<T>>): Promise<T> {
  const { data, error, response } = await call
  if (data !== undefined && response.ok) return data
  throw failure(error, response)
}

/** For a 204 answer: nothing to return, but a refusal still says why. */
export async function done(call: Promise<Result<unknown>>): Promise<void> {
  const { error, response } = await call
  if (!response.ok) throw failure(error, response)
}

function failure(error: unknown, response: Response): ApiError {
  const detail =
    error && typeof error === 'object' && 'detail' in error && typeof error.detail === 'string'
      ? error.detail
      : response.statusText || 'erreur'
  return new ApiError(response.status, detail)
}

/** Photos go through the API's proxy: no hotlinking, and the CSP stays `img-src 'self'`-friendly. */
export function imageUrl(url: string): string {
  return `/api/v1/img?u=${encodeURIComponent(url)}`
}
export type ByFurnishing = Schemas['ByFurnishing']
export type FurnishingSide = Schemas['FurnishingSide']
export type CommunesMap = Schemas['CommunesMap']
export type MapReference = Schemas['MapReference']
export type Commune = Schemas['CommuneOut']
export type Department = Schemas['DepartmentOut']
export type MapListings = Schemas['MapListings']
export type MapListing = Schemas['MapListing']
export type MapPoi = Schemas['MapPoi']
export type Agent = Schemas['AgentOut']
export type AgentInput = Schemas['AgentIn']
export type Schedule = Schemas['ScheduleOut']
export type ScheduleInput = Schemas['ScheduleIn']
export type Run = Schemas['RunOut']
export type AgentPatch = Schemas['AgentPatch']
