import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type Ref } from 'react'
import type { ChatResponse, TripSpec } from './api'
import { dateRange, destination, Heading, Icon, money, plural, TripBanner } from './design'

export type Turn = { message: string; reply: string; failed?: boolean }
export type Status = ChatResponse['status']

const pendingFields = [
  ['country', 'Destination'], ['start_date', 'Travel dates'], ['num_days', 'Duration'],
  ['budget_amount', 'Trip budget'], ['budget_currency', 'Currency'], ['party_size', 'Travelers'],
] as const

function budgetLabel(trip: TripSpec | null) {
  return trip?.budget_amount == null ? '' : money(trip.budget_amount, trip.budget_currency) +
    (trip.budget_scope === 'per_person' ? ' per person' : ' total')
}

export function Summary({ trip, status, canReview }: { trip: TripSpec | null; status: Status; canReview: boolean }) {
  const missing = pendingFields.filter(([key]) => trip?.[key] == null)
  const collected = [
    ['Destination', destination(trip)], ['Travel dates', dateRange(trip)],
    ['Duration', trip?.num_days ? plural(trip.num_days, 'day') : ''],
    ['Budget & currency', budgetLabel(trip) || trip?.budget_currency],
    ['Travelers', trip?.party_size ? plural(trip.party_size, 'traveler') : ''],
    ['Lodging cap', trip?.accommodation_budget_amount == null ? '' : money(trip.accommodation_budget_amount, trip.budget_currency)],
    ['Hotel class', trip?.hotel_stars ? plural(trip.hotel_stars, 'star') : ''],
    ['Minimum guest score', trip?.min_review_score == null ? '' : trip.min_review_score + ' / 10'],
  ].filter(([, value]) => value)
  const ready = pendingFields.length - missing.length
  const phase = status === 'confirmed' ? ['Confirmed', 'confirmed'] : canReview ? ['Ready to confirm', 'review'] : ['Collecting details', 'collecting']
  return <aside className="card summary" id="trip-summary" tabIndex={-1} aria-label="Persistent trip summary">
    <TripBanner trip={trip} label={status === 'confirmed' ? 'Confirmed journey' : status === 'error' ? 'Turn failed' : 'Draft journey'} />
    <div className="card-body">
      <div className="row"><h2>Trip specifications</h2><span className={'status-pill ' + phase[1]}>{phase[0]}</span></div>
      <div className="progress">
        <div className="row muted"><span>Essentials</span><span>{ready} of {pendingFields.length} ready</span></div>
        <div className="progress-track" role="progressbar" aria-label="Essential trip details" aria-valuemin={0}
          aria-valuemax={pendingFields.length} aria-valuenow={ready}><span style={{ width: ready / pendingFields.length * 100 + '%' }} /></div>
      </div>
      {collected.length > 0 && <dl className="summary-lines">
        {collected.map(([label, value]) => <div key={label}><dt><Icon name="check_circle" />{label}</dt><dd>{value}</dd></div>)}
      </dl>}
      {trip && trip.interests.length > 0 && <ul className="chips interests" aria-label="Interests">
        {trip.interests.map(interest => <li className="chip" key={interest}>{interest}</li>)}
      </ul>}
      {missing.length > 0 && <div className="still-needed"><h3>Still needed</h3>
        <ul>{missing.map(([key, label]) => <li key={key}><span>{label}</span><span className="chip sand">Missing</span></li>)}</ul>
      </div>}
      {canReview && <a className="button primary full" href="#confirmation">Review trip confirmation</a>}
      {status === 'confirmed' && <a className="button primary full" href="#overview">View trip overview</a>}
    </div>
  </aside>
}

function DetailsForm({ trip, pending, onSend }: { trip: TripSpec; pending: boolean; onSend: (message: string) => Promise<boolean> }) {
  async function update(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    const get = (name: string) => String(data.get(name) ?? '').trim()
    const date = get('start')
    const currency = get('currency')
    // The agent grounds amounts against the parsed number's spelling.
    const budget = get('budget') && String(Number(get('budget')))
    const lodging = get('lodging') && String(Number(get('lodging')))
    const notes = [
      get('country') && 'The destination country is ' + get('country'),
      date && 'The trip starts on ' + new Intl.DateTimeFormat('en-US', { dateStyle: 'long', timeZone: 'UTC' }).format(new Date(date + 'T00:00:00Z')),
      get('days') && 'The trip is ' + get('days') + ' days',
      get('travelers') && 'There are ' + get('travelers') + ' travelers',
      budget && 'My trip budget is ' + budget + (currency ? ' ' + currency : '') + (trip.budget_scope === 'per_person' ? ' per person' : ' in total'),
      lodging && 'My accommodation budget is ' + lodging + (currency ? ' ' + currency : '') + ' for the full stay',
      currency && !budget && !lodging && 'My budget currency is ' + currency,
    ].filter(Boolean)
    if (notes.length && await onSend(notes.join('. ') + '.')) form.reset()
  }
  return <details className="card details-form">
    <summary>Refine your trip details</summary>
    <form onSubmit={update}>
      <p className="muted">Fill in any details you’d like to add or change. Your update goes to the concierge.</p>
      <fieldset disabled={pending} className="detail-inputs">
        <label>Destination country<input name="country" maxLength={80} placeholder={trip.country ?? 'Country'} /></label>
        <label>Travel start date<input name="start" type="date" /></label>
        <label>Duration in days<input name="days" type="number" min="1" max="60" placeholder={String(trip.num_days ?? '')} /></label>
        <label>Travelers<input name="travelers" type="number" min="1" max="20" placeholder={String(trip.party_size ?? '')} /></label>
        <label>Trip budget<input name="budget" type="number" min="0.01" step="0.01" placeholder={String(trip.budget_amount ?? '')} /></label>
        <label>Budget currency<select name="currency" defaultValue=""><option value="">Choose a currency</option>
          {['USD', 'EUR', 'GBP', 'EGP'].map(code => <option key={code}>{code}</option>)}</select></label>
        <label>Full-stay lodging cap<input name="lodging" type="number" min="0.01" step="0.01" placeholder={String(trip.accommodation_budget_amount ?? '')} /></label>
      </fieldset>
      <button type="submit" className="button primary" disabled={pending}>Send updates</button>
    </form>
  </details>
}

function upcomingDate(monthsAhead: number) {
  const date = new Date()
  date.setDate(10)
  date.setMonth(date.getMonth() + monthsAhead)
  return new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', year: 'numeric' }).format(date)
}

// Starter prompts only fill the composer; nothing is sent until the traveler chooses to.
function starters() {
  return [
    ['flight_takeoff', 'A city break', 'I’d like a 5-day trip to Kyoto, Japan starting ' + upcomingDate(5) + ' for 2 people. Our budget is 3,000 euros in total and we love food and history.'],
    ['villa', 'Find a New York hotel', 'Plan 3 days in New York, United States from ' + upcomingDate(6) + ' for 2 adults. Total budget 4,000 US dollars, with 2,000 US dollars for accommodation.'],
    ['forest', 'Somewhere outdoors', 'We are 4 friends hoping to spend a week hiking in Switzerland, starting ' + upcomingDate(7) + ', with 6,000 GBP in total.'],
  ] as const
}

function Thinking() {
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    const timer = setTimeout(() => setSlow(true), 12_000)
    return () => clearTimeout(timer)
  }, [])
  return <div className="message concierge">
    <span className="avatar" aria-hidden="true"><Icon name="auto_awesome" /></span>
    <div className="bubble thinking">
      <span className="dots" aria-hidden="true"><i /><i /><i /></span>
      <span role="status">{slow ? 'Still thinking — the local model can take up to a minute.' : 'Your concierge is thinking…'}</span>
    </div>
  </div>
}

export function Planner({ trip, status, turns, canReview, draft, pending, pendingMessage, error, lodging, composer, destinationContext,
  hotelCount, online, onRetryConnection, onDraft, onSend }: {
  trip: TripSpec | null; status: Status; turns: Turn[]; canReview: boolean; draft: string; pending: boolean; pendingMessage: string;
  error: string; lodging: boolean; composer: Ref<HTMLTextAreaElement>; onDraft: (value: string) => void;
  destinationContext: { name: string; note: string } | null; hotelCount: number; online: boolean | null;
  onRetryConnection: () => void; onSend: (message: string) => Promise<boolean>
}) {
  const transcript = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (transcript.current) transcript.current.scrollTop = transcript.current.scrollHeight
  }, [turns.length, pending])

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void onSend(draft)
  }

  function sendOnEnter(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      if (!pending && draft.trim()) event.currentTarget.form?.requestSubmit()
    }
  }

  const lastTurn = turns.at(-1)
  const settled = !pending && !!lastTurn && !lastTurn.failed
  return <div className="planning-grid">
    <section className="stack">
      <Heading eyebrow={trip ? 'Refining your journey' : 'Concierge planning'} title={trip ? 'Shape your journey' : 'Let’s plan somewhere wonderful.'}>
        {trip ? 'Review the details as they come together, or add anything that’s missing.' : 'Tell us where you’d like to go and what you have in mind.'}
      </Heading>
      <button className="text-link summary-jump" type="button" onClick={() => {
        const summary = document.getElementById('trip-summary')
        summary?.scrollIntoView()
        summary?.focus({ preventScroll: true })
      }}>Jump to trip summary</button>
      <div className="card chat">
        <div className="transcript" role="log" aria-label="Planning conversation" ref={transcript} tabIndex={0}>
          {turns.length === 0 && !pending && <div className="chat-welcome">
            <span className="avatar large" aria-hidden="true"><Icon name="auto_awesome" /></span>
            <h2>Hello, I’m your travel concierge.</h2>
            <p className="muted">Tell me where you’d like to go, when, for how long, how many of you are travelling, and your budget. I’ll ask for anything that’s missing.</p>
            <ul className="starters" aria-label="Example requests">
              {starters().map(([icon, title, text]) => <li key={title}>
                <button type="button" className="starter" onClick={() => onDraft(text)}>
                  <Icon name={icon} /><span><strong>{title}</strong><span className="muted">{text}</span></span>
                </button>
              </li>)}
            </ul>
          </div>}
          {turns.map((turn, index) => <div className="turn" key={index}>
            <div className="message traveler">
              <div className="bubble"><span className="sr-only">You: </span>{turn.message}</div>
            </div>
            <div className={'message concierge' + (turn.failed ? ' failed' : '')}>
              <span className="avatar" aria-hidden="true"><Icon name={turn.failed ? 'error' : 'auto_awesome'} /></span>
              <div className="bubble"><span className="sr-only">Concierge: </span>{turn.reply}</div>
            </div>
          </div>)}
          {pending && <div className="turn">
            {pendingMessage && <div className="message traveler"><div className="bubble sending">{pendingMessage}</div></div>}
            <Thinking />
          </div>}
          {settled && status === 'confirmed' && hotelCount > 0 && <a className="chat-callout" href="#hotels">
            <Icon name="villa" /><span><strong>{hotelCount === 1 ? '1 stay' : hotelCount + ' stays'} matched your trip</strong>
            <span className="muted">Compare live offers and choose one for your budget.</span></span><Icon name="arrow_forward" />
          </a>}
          {settled && canReview && <a className="chat-callout" href="#confirmation">
            <Icon name="fact_check" /><span><strong>Your trip details are ready</strong>
            <span className="muted">Review the summary and confirm, or simply reply “yes”.</span></span><Icon name="arrow_forward" />
          </a>}
        </div>
        <form onSubmit={submit} className="composer">
          {online === false && <div className="banner" role="alert">
            <Icon name="cloud_off" /><p>The travel planner service isn’t reachable. Make sure the FastAPI backend is running.</p>
            <button type="button" className="text-link" onClick={onRetryConnection}>Check again</button>
          </div>}
          {destinationContext && <div className="row guide-context">
            <p><strong>Destination inspiration</strong> · {destinationContext.name}</p>
            {draft && !draft.includes(destinationContext.name) && <button className="text-link" type="button" disabled={pending}
              onClick={() => onDraft(destinationContext.note)}>Replace draft with destination note</button>}
          </div>}
          <label htmlFor="trip-message" className={turns.length && !lodging ? 'sr-only' : undefined}>
            {lodging ? 'Accommodation preferences' : turns.length ? 'Continue planning' : 'Describe your ideal trip'}
          </label>
          {error && <p className="error" role="alert"><Icon name="error" />{error}</p>}
          <div className="composer-field">
            <textarea id="trip-message" ref={composer} rows={2} required maxLength={1000} readOnly={pending}
              value={draft} onChange={event => onDraft(event.target.value)} onKeyDown={sendOnEnter} aria-describedby="message-hint message-length"
              placeholder={lodging ? 'Include your full-stay budget, star rating, or minimum guest score.' : turns.length ? 'Reply to your concierge…' : 'Where would you like to go?'} />
            <button className="button primary send" disabled={pending || !draft.trim()} aria-label={pending ? 'Sending' : 'Send message'}>
              <Icon name={pending ? 'hourglass_top' : 'send'} />
            </button>
          </div>
          <div className="row composer-meta">
            <p id="message-hint" className="muted">{lodging ? 'Use an explicit currency and mention accommodation when giving your lodging budget.' : 'Enter to send · Shift + Enter for a new line'}</p>
            <span id="message-length" className={'muted' + (draft.length > 900 ? ' warn' : '')}>{draft.length} / 1,000</span>
          </div>
        </form>
      </div>
      {trip && <DetailsForm trip={trip} pending={pending} onSend={onSend} />}
    </section>
    <Summary trip={trip} status={status} canReview={canReview} />
  </div>
}

export function Confirmation({ trip, status, canReview, pending, error, reply, onConfirm }: {
  trip: TripSpec | null; status: Status; canReview: boolean; pending: boolean; error: string; reply?: string; onConfirm: () => void
}) {
  const confirmed = status === 'confirmed'
  const preferences = [
    trip?.hotel_stars && plural(trip.hotel_stars, 'star'),
    trip?.min_review_score != null && 'Guest score ' + trip.min_review_score + '+',
    trip?.accommodation_budget_amount != null && money(trip.accommodation_budget_amount, trip.budget_currency) + ' for the stay',
  ].filter(Boolean).join(' · ')
  return <div className="confirmation stack">
    <Heading eyebrow="Journey confirmation" title={confirmed ? 'Your journey is confirmed' : 'Review your journey details'}>
      {confirmed ? 'Review your confirmed details or continue to accommodation.' : 'Check the details below before confirming with your concierge.'}
    </Heading>
    <article className="card">
      <TripBanner trip={trip} label="Selected destination">{dateRange(trip) && <p>{dateRange(trip)}</p>}</TripBanner>
      <dl className="confirmation-grid">
        <div><dt>Destination</dt><dd>{destination(trip) || 'Needed'}</dd></div>
        <div><dt>Dates & duration</dt><dd>{[dateRange(trip), trip?.num_days && plural(trip.num_days, 'day')].filter(Boolean).join(' · ') || 'Needed'}</dd></div>
        <div><dt>Budget & currency</dt><dd>{budgetLabel(trip) || 'Needed'}</dd></div>
        <div><dt>Travelers</dt><dd>{trip?.party_size ? plural(trip.party_size, 'traveler') : 'Needed'}</dd></div>
        <div><dt>Interests</dt><dd className="capitalize">{trip?.interests.join(' · ') || 'None provided'}</dd></div>
        <div><dt>Hotel preferences</dt><dd>{preferences || 'None provided'}</dd></div>
      </dl>
      <div className="card-actions">
        {confirmed ? <p>Trip details have been confirmed by the concierge.</p> :
          <p>{canReview ? 'Confirming may return accommodation options for supported stays.' : 'Continue in the planner until the concierge asks you to confirm.'}</p>}
        {reply && !error && (confirmed || !canReview) && <p>{reply}</p>}
        <div className="controls"><a className="button outline" href="#planner">Edit details</a>
          {confirmed ? <a className="button primary" href="#hotels">Continue to accommodation</a> :
            <button className="button primary" onClick={onConfirm} disabled={!canReview || pending}>{pending ? 'Confirming…' : 'Confirm my trip'}</button>}
        </div>
        {pending && <p role="status">Waiting for your concierge…</p>}
        {error && <p className="error" role="alert">{error}</p>}
      </div>
    </article>
  </div>
}
