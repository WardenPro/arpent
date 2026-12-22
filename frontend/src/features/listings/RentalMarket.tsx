import { useState } from 'react'
import type { ListingDetail } from '../../api/client'
import { SegButton, Segmented } from '../../components/Segmented'
import { MarketBlock } from './MarketBlock'
import { RentsBlock } from './RentsBlock'

/**
 * The market around a rental: the rents asked, or at a click the sales and
 * their price per m² that the page used to show. Rents come first, and alone
 * when DVF has no sale around.
 */
export function RentalMarket({ detail }: { detail: ListingDetail }) {
  const [view, setView] = useState<'rents' | 'sales'>('rents')
  const hasSales = (detail.sales ?? []).length > 0 || (detail.cells ?? []).length > 0
  return (
    <div className="flex flex-col gap-3">
      {hasSales && (
        <div>
          <Segmented label="Prix affichés">
            <SegButton active={view === 'rents'} onClick={() => setView('rents')}>
              Loyers
            </SegButton>
            <SegButton active={view === 'sales'} onClick={() => setView('sales')}>
              Ventes et prix au m²
            </SegButton>
          </Segmented>
        </div>
      )}
      {view === 'rents' ? (
        <RentsBlock listing={detail.listing} rents={detail.rents} />
      ) : (
        <MarketBlock detail={detail} />
      )}
    </div>
  )
}
