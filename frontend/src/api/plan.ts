import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useKnownMe, useMonth } from './account'
import { api, unwrap, type Me, type Month, type Plan } from './client'

/**
 * What the account may use. Undefined before it is known, which locks nothing:
 * the server holds the rule (402), a page only says it in advance.
 */
export function usePlan(): Plan | undefined {
  return useKnownMe()?.plan
}

/** Is this a free account, whose padlocks are shown? */
export function useLocked(): boolean {
  return usePlan()?.subscriber === false
}

/** The questions left before the limit; null where there is none, or it is not known. */
export function questionsLeft(month: Month | undefined): number | null {
  if (!month?.limit_questions) return null
  return Math.max(0, month.limit_questions - month.questions)
}

export function useQuestionsLeft(): { month?: Month; left: number | null } {
  const month = useMonth().data
  return { month, left: questionsLeft(month) }
}

/**
 * The one suggested offer price of a free account, spent on this ad. The ad then
 * reads it like a subscriber's; with no price to give, nothing is spent.
 */
export function useTryOffer(id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/listings/{listing_id}/offer', { params: { path: { listing_id: id } } }),
      ),
    onSuccess: (offer) => {
      if (!offer.advice) return
      client.setQueryData(['listing', id, 'offer', null], offer)
      client.setQueryData<Me | null>(
        ['me'],
        (me) => me && { ...me, plan: { ...me.plan, offer_listing_id: id } },
      )
    },
  })
}
