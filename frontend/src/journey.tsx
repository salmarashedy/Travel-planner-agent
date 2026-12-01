import { useState } from 'react'
import type { Hotel, TripSpec } from './api'
import { dateRange, destination, Empty, Heading, Icon, money, plural, TripBanner } from './design'
import type { Status } from './planning'

function stayLength(trip: TripSpec | null) {
  return trip?.num_days && trip.num_days > 1 ? plural(trip.num_days - 1, 'night') : ''
}

function tripFacts(trip: TripSpec | null) {
  return [dateRange(trip), trip?.num_days && plural(trip.num_days, 'day'), trip?.party_size && plural(trip.party_size, 'traveler')].filter(Boolean).join(' · ')
}

function Stars({ hotel }: { hotel: Hotel }) {
  return hotel.stars == null ? 'Star rating unavailable' : plural(hotel.stars, 'star')
}

function StarRow({ hotel }: { hotel: Hotel }) {
  if (hotel.stars == null || hotel.stars < 1) return <p className="eyebrow">Star rating unavailable</p>
  return <p className="star-row" aria-label={plural(hotel.stars, 'star') + ' hotel'}>
    {Array.from({ length: Math.min(hotel.stars, 5) }, (_, index) => <Icon key={index} name="star" />)}
  </p>
}

// Derived from the quoted full-stay total; the backend checks out after num_days - 1 nights.
function nightlyRate(trip: TripSpec | null, hotel: Hotel) {
  const nights = trip?.num_days && trip.num_days > 1 ? trip.num_days - 1 : null
  const total = Number(hotel.stay_total)
  return nights && Number.isFinite(total) ? Math.round(total / nights * 100) / 100 : null
}

export function Hotels({ trip, hotels, status, reply, compared, selected, onCompare, onSelect, onPreferences }: {
  trip: TripSpec | null; hotels: Hotel[]; status: Status; reply?: string; compared: Hotel[]; selected?: Hotel;
  onCompare: (hotel: Hotel) => void; onSelect: (hotel: Hotel) => void; onPreferences: () => void
}) {
  const [stars, setStars] = useState('')
  const [score, setScore] = useState('')
  const [price, setPrice] = useState('')
  const [sort, setSort] = useState('recommended')
  const results = hotels.filter(hotel => (!stars || hotel.stars === Number(stars)) &&
    (!score || (hotel.guest_score != null && Number(hotel.guest_score) >= Number(score))) &&
    (!price || Number(hotel.stay_total) <= Number(price)))
  if (sort === 'price') results.sort((a, b) => Number(a.stay_total) - Number(b.stay_total))

  return <div className="stack">
    <Heading eyebrow={['Tailored accommodations', dateRange(trip)].filter(Boolean).join(' · ')}
      title={destination(trip) ? 'Curated stays for ' + destination(trip) : 'Discover your stay'}
      action={compared.length >= 2 && <a className="button primary" href="#compare"><Icon name="compare_arrows" />Compare selected ({compared.length})</a>}>
      {tripFacts(trip) || 'Review accommodation options for your confirmed trip.'}
    </Heading>
    {hotels.length === 0 ? <Empty icon="villa" title={status === 'confirmed' ? 'Accommodation for your journey' : 'Confirm your trip to continue'}>
      <p>{status === 'confirmed' ? reply : 'Return to your planner to complete and confirm your trip details.'}</p>
      {status === 'confirmed' ? <button className="button primary" onClick={onPreferences}>Set accommodation preferences</button> : <a href="#planner" className="button primary">Return to planner</a>}
      <p className="muted">Hotel search currently supports New York stays of at least two days for two adults in one room, priced in USD.</p>
    </Empty> : <>
      <section className="card filters" aria-label="Filter hotel results">
        <label>Maximum stay total{trip?.budget_currency && ' (' + trip.budget_currency + ')'}
          <input type="number" min="0" step="0.01" placeholder="Any price" value={price} onChange={event => setPrice(event.target.value)} />
        </label>
        <label>Hotel stars<select value={stars} onChange={event => setStars(event.target.value)}><option value="">All ratings</option>
          {[...new Set(hotels.map(hotel => hotel.stars))].filter(value => value != null).sort((a, b) => b - a).map(value => <option key={value} value={value}>{plural(value, 'star')}</option>)}
        </select></label>
        <label>Guest score<select value={score} onChange={event => setScore(event.target.value)}><option value="">All scores</option>
          {[7, 8, 9].map(value => <option key={value} value={value}>{value}+</option>)}
        </select></label>
        <label>Sort by<select value={sort} onChange={event => setSort(event.target.value)}><option value="recommended">Recommendation order</option><option value="price">Lowest stay total</option></select></label>
        <button className="button outline" onClick={onPreferences}>Edit search preferences</button>
      </section>
      <p role="status" className="muted">Showing {results.length} of {hotels.length} live {hotels.length === 1 ? 'offer' : 'offers'}, {sort === 'price' ? 'lowest stay total first' : 'ranked by guest score'}. Select up to three to compare. Prices are full-stay totals for one room.</p>
      {results.length === 0 && <Empty icon="search" title="No stays match these filters"><button className="button outline" onClick={() => { setStars(''); setScore(''); setPrice('') }}>Clear filters</button></Empty>}
      <div className="hotel-grid">{results.map(hotel => {
        const checked = compared.some(item => item.hotel_id === hotel.hotel_id)
        const rank = hotels.indexOf(hotel) + 1
        const isSelected = selected?.hotel_id === hotel.hotel_id
        const perNight = nightlyRate(trip, hotel)
        return <article className={'card stay-card' + (isSelected ? ' is-selected' : '')} key={hotel.hotel_id}>
          <div className="stay-mark">
            {sort === 'recommended' && <span className="rank">{rank === 1 ? 'Top pick' : '#' + rank}</span>}
            {isSelected && <span className="rank selected-tag"><Icon name="check" />Your stay</span>}
            <Icon name="villa" />
          </div>
          <div className="card-body">
            <StarRow hotel={hotel} />
            <h2>{hotel.name}</h2>
            {hotel.guest_score == null ? <p className="muted">Guest score unavailable</p> :
              <p className="score"><span className="score-badge">{hotel.guest_score}</span> guest score out of 10</p>}
          </div>
          <div className="card-actions">
            <div><strong className="price">{money(hotel.stay_total, hotel.currency)}</strong>
              <p className="muted">{[stayLength(trip) || 'Full stay', perNight && '≈ ' + money(perNight, hotel.currency) + ' / night'].filter(Boolean).join(' · ')}</p></div>
            <div className="controls">
              <label className="check"><input type="checkbox" checked={checked} disabled={!checked && compared.length >= 3} onChange={() => onCompare(hotel)} />Compare<span className="sr-only"> {hotel.name}</span></label>
              <button className="button primary" disabled={selected?.hotel_id === hotel.hotel_id} onClick={() => onSelect(hotel)}>{selected?.hotel_id === hotel.hotel_id ? 'Selected' : 'Select stay'}</button>
            </div>
          </div>
        </article>
      })}</div>
    </>}
  </div>
}

export function Comparison({ hotels, trip, selected, onSelect }: {
  hotels: Hotel[]; trip: TripSpec | null; selected?: Hotel; onSelect: (hotel: Hotel) => void
}) {
  const rows = [
    ['Total stay price', (hotel: Hotel) => money(hotel.stay_total, hotel.currency)],
    ['Star classification', (hotel: Hotel) => hotel.stars == null ? 'Unavailable' : plural(hotel.stars, 'star')],
    ['Guest score', (hotel: Hotel) => hotel.guest_score == null ? 'Unavailable' : hotel.guest_score + ' / 10'],
    ['Trip budget after stay', (hotel: Hotel) => {
      const balance = budgetNumbers(trip, hotel).balance
      return balance == null ? 'Unavailable' : money(balance, hotel.currency)
    }],
  ] as const
  return <div className="stack">
    <a className="text-link back" href="#hotels">Back to all stays</a>
    <Heading title="Compare selected stays">{[stayLength(trip), tripFacts(trip)].filter(Boolean).join(' · ')}</Heading>
    {hotels.length < 2 ? <Empty icon="compare_arrows" title="Choose at least two stays"><a className="button primary" href="#hotels">Browse stays</a></Empty> :
      <div className="card comparison-scroll" tabIndex={0} aria-label="Scrollable hotel comparison">
        <table className="comparison">
          <thead><tr><th scope="col"><h2>Property overview</h2></th>{hotels.map(hotel => <th scope="col" key={hotel.hotel_id}>
            <h2>{hotel.name}</h2><button className="button outline" disabled={hotel.hotel_id === selected?.hotel_id} onClick={() => onSelect(hotel)}>
              {hotel.hotel_id === selected?.hotel_id ? 'Selected stay' : 'Select stay'}
            </button>
          </th>)}</tr></thead>
          <tbody>{rows.map(([label, getValue]) => <tr key={label}><th scope="row">{label}</th>{hotels.map(hotel => <td key={hotel.hotel_id}>{getValue(hotel)}</td>)}</tr>)}</tbody>
        </table>
      </div>}
  </div>
}

function budgetNumbers(trip: TripSpec | null, hotel?: Hotel) {
  const groupSize = trip?.budget_scope === 'per_person' ? trip.party_size : 1
  const cap = trip?.budget_amount != null && trip.budget_currency && groupSize
    ? Math.round(trip.budget_amount * groupSize * 100) / 100 : null
  const stay = hotel && hotel.currency === trip?.budget_currency ? Number(hotel.stay_total) : null
  const balance = cap != null && stay != null ? Math.round((cap - stay) * 100) / 100 : null
  return { cap, stay, balance }
}

export function Overview({ trip, status, selected }: { trip: TripSpec | null; status: Status; selected?: Hotel }) {
  const { cap, balance } = budgetNumbers(trip, selected)
  const milestones = [
    ['Trip brief', trip ? 'Details started' : 'Awaiting your first note', !!trip],
    ['Details confirmed', status === 'confirmed' ? 'Confirmed by the concierge' : 'Awaiting confirmation', status === 'confirmed'],
    ['Hotel selected', selected?.name ?? 'No stay selected', !!selected],
    ['Daily itinerary', 'Future experience', false],
  ] as const
  return <div className="stack">
    <section className="overview-hero card"><TripBanner trip={trip} heading="h1" label={status === 'confirmed' ? 'Confirmed journey' : 'Trip overview'}>
      {tripFacts(trip) && <p>{tripFacts(trip)}</p>}
      <div className="controls">
        <a className="button light" href="#planner">{trip ? 'Edit journey' : 'Plan your journey'}</a>
        {status === 'confirmed' && <a className="button light" href="#confirmation">Review confirmed details</a>}
      </div>
    </TripBanner></section>
    <section className="card card-body"><h2>Journey readiness</h2><ul className="milestones">
      {milestones.map(([title, text, done]) => <li key={title}><Icon name={done ? 'check_circle' : 'schedule'} /><div><strong>{title}</strong><p className="muted">{text}</p></div></li>)}
    </ul></section>
    <div className="overview-grid">
      <article className="card card-body stack">
        <p className="eyebrow">Selected accommodation</p><h2>{selected?.name ?? 'No stay selected'}</h2>
        {selected && <><p><Stars hotel={selected} />{selected.guest_score && ' · Guest score ' + selected.guest_score + ' / 10'}</p><p>{money(selected.stay_total, selected.currency)}{stayLength(trip) && ' · ' + stayLength(trip)}</p></>}
        <a className="button outline" href="#hotels">{selected ? 'Change stay' : 'Browse stays'}</a>
      </article>
      <article className="card card-body stack budget-tint">
        <p className="eyebrow">Budget summary</p><h2>{cap == null ? 'Budget pending' : money(cap, trip?.budget_currency ?? null)}</h2>
        {balance != null && <p>{money(balance, trip?.budget_currency ?? null)} after the selected stay</p>}
        <a className="text-link" href="#budget">Full breakdown</a>
      </article>
    </div>
  </div>
}

export function Budget({ trip, selected }: { trip: TripSpec | null; selected?: Hotel }) {
  const currency = trip?.budget_currency ?? null
  const { cap, stay, balance } = budgetNumbers(trip, selected)
  const share = stay != null && cap != null && cap > 0 ? Math.round(stay / cap * 100) : null
  const display = (value: number | null) => value == null ? 'Pending' : money(value, currency)
  return <div className="stack">
    <Heading eyebrow={destination(trip) || undefined} title="Budget overview">
      See your trip budget and the effect of a selected stay on what remains.
    </Heading>
    <section className="budget-metrics">
      <article className="card card-body"><p>Full trip budget</p><h2>{display(cap)}</h2><p className="muted">{tripFacts(trip)}</p></article>
      <article className="card card-body"><p>Selected accommodation</p><h2>{display(stay)}</h2><p className="muted">{selected?.name ?? 'Select a stay to include its quote'}</p></article>
      <article className="card card-body budget-tint"><p>Balance after accommodation</p><h2>{display(balance)}</h2><p className="muted">{balance != null && balance < 0 ? 'The selected stay exceeds your trip budget' : 'Before other trip costs'}</p></article>
    </section>
    <section className="budget-grid">
      <article className="card card-body stack"><h2>Allocation split</h2>
        {share == null ? <p className="muted">Set a trip budget and select a stay in the same currency to see the split.</p> :
          <><div className="allocation-ring" style={{ background: `conic-gradient(var(--forest) ${Math.min(share, 100)}%, var(--stone) 0)` }}><span>{share}%</span></div>
          <p className="center">Share of the trip budget for the selected stay</p></>}
      </article>
      <article className="card card-body stack"><h2>Category breakdown</h2>
        <dl className="budget-lines">
          <div><dt>Accommodation</dt><dd>{display(stay)}</dd></div>
          <div><dt>Food & culinary</dt><dd>Unestimated</dd></div>
          <div><dt>Activities & culture</dt><dd>Unestimated</dd></div>
          <div><dt>Transportation</dt><dd>Unestimated</dd></div>
          <div><dt>Balance after accommodation</dt><dd>{display(balance)}</dd></div>
        </dl>
      </article>
    </section>
  </div>
}
