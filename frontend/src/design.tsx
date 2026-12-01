import type { ReactNode } from 'react'
import type { TripSpec } from './api'
import { destinationLink, destinations } from './destinations'

type Page = 'planner' | 'confirmation' | 'hotels' | 'compare' | 'overview' | 'itinerary' | 'budget'

export function Icon({ name }: { name: string }) {
  return <span className="icon" aria-hidden="true">{name}</span>
}

export function Brand() {
  return <a className="brand" href="#home"><Icon name="explore" />Travel Planner</a>
}

const navigation = [
  ['planner', 'Plan trip'], ['hotels', 'Hotels'], ['overview', 'Trip overview'],
  ['itinerary', 'Itinerary'], ['budget', 'Budget'],
] as const

export function Header({ page, hasTrip, hotelCount, pending, onReset }: {
  page: Page; hasTrip: boolean; hotelCount: number; pending: boolean; onReset: () => void
}) {
  const current = page === 'confirmation' ? 'planner' : page === 'compare' ? 'hotels' : page
  return <header className="workspace-header"><div className="frame workspace-nav">
    <Brand />
    <nav aria-label="Trip navigation">
      {navigation.map(([key, label]) => <a key={key} href={'#' + key} aria-current={key === current ? 'page' : undefined}>
        {label}{key === 'hotels' && hotelCount > 0 && <span className="nav-count">{hotelCount}<span className="sr-only"> stays found</span></span>}
      </a>)}
    </nav>
    {hasTrip && <button className="button outline reset" type="button" disabled={pending} onClick={onReset}>New trip</button>}
  </div></header>
}

export function photo(asset: string) {
  return import.meta.env.BASE_URL + (asset === 'santorini' ? 'aegean.jpg' : 'stitch-' + asset + '.jpg')
}

export function Landing() {
  return <>
    <section className="hero" id="home">
      <img className="hero-photo" src={photo('amalfi')} alt="" fetchPriority="high" />
      <div className="hero-shade" />
      <header className="frame landing-nav"><Brand /><nav aria-label="Main navigation">
        <a href="#explore">Explore</a><a href="#how-it-works">How it works</a>
      </nav></header>
      <main id="main-content" className="frame hero-content" tabIndex={-1}>
        <p className="eyebrow">Your next journey starts here</p>
        <h1>The world is waiting.<br />Where will you go?</h1>
        <p>Discover places, plan meaningful experiences, and make every journey yours.</p>
        <a className="button primary" href="#planner">Plan your journey</a>
      </main>
    </section>
    <section className="frame editorial-section" id="explore">
      <div className="section-heading">
        <p className="eyebrow">Curated destinations</p>
        <h2>Places shaped by stillness and craft</h2>
      </div>
      <div className="destination-grid">
        {destinations.map(guide => <article className="card destination-card" key={guide.asset}>
          <img src={photo(guide.asset)} alt="" loading="lazy" />
          <div className="card-body">
            <p className="eyebrow">{guide.country}</p><h3>{guide.name}</h3><p>{guide.description}</p>
            <a href={destinationLink(guide)} className="text-link">Explore {guide.name}</a>
          </div>
        </article>)}
      </div>
    </section>
    <section className="process" id="how-it-works"><div className="frame editorial-section">
      <div className="section-heading"><p className="eyebrow">How it works</p><h2>Thoughtful planning, without the noise</h2></div>
      <div className="destination-grid">
        <article><Icon name="chat_bubble_outline" /><h3>Share your vision naturally</h3><p>Describe where you want to go, how long you have, and what you enjoy.</p></article>
        <article><Icon name="tune" /><h3>Refine the essentials</h3><p>Complete the dates, budget, and traveler count in one planning workspace.</p></article>
        <article><Icon name="villa" /><h3>Discover available stays</h3><p>For supported trips, compare hotel recommendations and total stay prices.</p></article>
      </div>
    </div></section>
    <section className="frame editorial-section"><div className="editorial-cta">
      <h2>Ready to shape your next journey?</h2><a href="#planner" className="button light">Plan your journey</a>
    </div></section>
    <footer className="landing-footer"><div className="frame landing-nav"><Brand /><nav aria-label="Footer navigation"><a href="#explore">Destinations</a><a href="#how-it-works">How it works</a></nav></div></footer>
  </>
}

export function Heading({ eyebrow, title, children, action }: {
  eyebrow?: string; title: string; children?: ReactNode; action?: ReactNode
}) {
  return <header className="page-heading">
    <div>{eyebrow && <p className="eyebrow">{eyebrow}</p>}<h1>{title}</h1>{children && <p className="intro">{children}</p>}</div>
    {action}
  </header>
}

export function destination(trip: TripSpec | null) {
  const region = trip?.region?.trim()
  const country = trip?.country?.trim()
  // The agent sometimes stores the country as the region too; show it once.
  if (region && country && region.toLowerCase() === country.toLowerCase()) return country
  return [region, country].filter(Boolean).join(', ')
}

export function tripPhoto(trip: TripSpec | null) {
  const region = trip?.region?.toLowerCase() ?? ''
  if (trip?.country === 'Italy' && region.includes('amalfi')) return photo('amalfi')
  const match = destinations.find(item => item.country === trip?.country && region === item.name.toLowerCase())
  return match ? photo(match.asset) : undefined
}

export function TripBanner({ trip, label, heading = 'h2', children }: {
  trip: TripSpec | null; label: string; heading?: 'h1' | 'h2'; children?: ReactNode
}) {
  const src = tripPhoto(trip)
  const Title = heading
  return <div className={'trip-banner' + (src ? ' has-photo' : '')}>
    {src && <img src={src} alt="" />}
    <div><p className="eyebrow">{label}</p><Title>{destination(trip) || 'Your journey'}</Title>{children}</div>
  </div>
}

export function dateRange(trip: TripSpec | null) {
  if (!trip?.start_date) return ''
  const start = new Date(trip.start_date + 'T00:00:00Z')
  const format = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })
  if (!trip.num_days || trip.num_days === 1) return format.format(start)
  const end = new Date(start)
  end.setUTCDate(start.getUTCDate() + trip.num_days - 1)
  return format.formatRange(start, end)
}

export function money(amount: number | string, currency: string | null) {
  const value = typeof amount === 'number'
    ? new Intl.NumberFormat('en', { maximumFractionDigits: 2 }).format(amount)
    : amount
  return currency ? currency + ' ' + value : value
}

export function plural(value: number, noun: string) {
  return value + ' ' + noun + (value === 1 ? '' : 's')
}

export function Empty({ icon, title, children }: { icon: string; title: string; children?: ReactNode }) {
  return <div className="card empty"><Icon name={icon} /><h2>{title}</h2>{children}</div>
}
