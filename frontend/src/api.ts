export interface TripSpec {
  country: string | null
  region: string | null
  start_date: string | null
  num_days: number | null
  budget_amount: number | null
  accommodation_budget_amount: number | null
  budget_currency: 'EUR' | 'USD' | 'EGP' | 'GBP' | null
  budget_scope: 'total' | 'per_person'
  party_size: number | null
  hotel_stars: number | null
  min_review_score: number | null
  interests: Array<'history' | 'food' | 'nature' | 'shopping' | 'adventure' | 'beaches'>
  from_memory: string[]
  // one entry per hotel room; null until the traveler says how to split the group
  rooms?: Array<{ adults: number; children_ages: number[] }> | null
}

export interface Hotel {
  hotel_id: string
  name: string
  stars: number | null
  guest_score: string | null
  stay_total: string
  currency: string
}

export interface ChatResponse {
  reply: string
  trip_spec: TripSpec | null
  status: 'collecting' | 'confirmed' | 'error'
  hotels: Hotel[]
}

// The local model can take a while on a cold start, so allow a generous wait.
const requestTimeout = 180_000

function apiBase() {
  return (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/+$/, '')
}

export class PlannerError extends Error {}

async function errorDetail(response: Response) {
  try {
    const body = await response.json()
    return typeof body?.detail === 'string' ? body.detail : ''
  } catch {
    return ''
  }
}

// FastAPI serialises Decimal fields as strings; accept numbers too.
function readHotel(value: unknown): Hotel | null {
  if (!value || typeof value !== 'object') return null
  const hotel = value as Record<string, unknown>
  const text = (field: unknown) => typeof field === 'string' ? field : typeof field === 'number' ? String(field) : null
  const stayTotal = text(hotel.stay_total)
  if (typeof hotel.hotel_id !== 'string' || typeof hotel.name !== 'string' || stayTotal == null) return null
  return {
    hotel_id: hotel.hotel_id,
    name: hotel.name,
    stars: typeof hotel.stars === 'number' ? hotel.stars : null,
    guest_score: text(hotel.guest_score),
    stay_total: stayTotal,
    currency: typeof hotel.currency === 'string' ? hotel.currency : '',
  }
}

function readTrip(value: unknown): TripSpec | null {
  if (!value || typeof value !== 'object') return null
  const trip = value as TripSpec
  return {
    ...trip,
    interests: Array.isArray(trip.interests) ? trip.interests : [],
    from_memory: Array.isArray(trip.from_memory) ? trip.from_memory : [],
    budget_scope: trip.budget_scope === 'per_person' ? 'per_person' : 'total',
  }
}

export async function sendChat(sessionId: string, message: string): Promise<ChatResponse> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), requestTimeout)
  let response: Response
  try {
    response = await fetch(apiBase() + '/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, message }),
      signal: controller.signal,
    })
  } catch (failure) {
    if (controller.signal.aborted) throw new PlannerError('The travel planner took too long to answer. Please try again.')
    throw new PlannerError('Could not reach the travel planner. Check that the backend is running and try again.', { cause: failure })
  } finally {
    clearTimeout(timer)
  }

  if (response.status === 422) throw new PlannerError('Please enter a message between 1 and 1,000 characters.')
  if (!response.ok) {
    const detail = await errorDetail(response)
    if (detail) throw new PlannerError(detail + ' Please try again shortly.')
    // A dev or hosting proxy reports a stopped backend as a bare 5xx.
    if (response.status >= 500 && !(await checkHealth())) {
      throw new PlannerError('Could not reach the travel planner. Check that the backend is running and try again.')
    }
    throw new PlannerError('The travel planner is unavailable (HTTP ' + response.status + '). Please try again.')
  }

  let data: Record<string, unknown>
  try {
    data = await response.json()
  } catch {
    throw new PlannerError('The planner returned an unreadable response.')
  }
  const status = data?.status
  if (typeof data?.reply !== 'string' || (status !== 'collecting' && status !== 'confirmed' && status !== 'error')) {
    throw new PlannerError('The planner returned an unexpected response.')
  }
  const hotels = Array.isArray(data.hotels) ? data.hotels.map(readHotel).filter(hotel => hotel != null) : []
  return { reply: data.reply, status, trip_spec: readTrip(data.trip_spec), hotels }
}

export async function checkHealth(): Promise<boolean> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 5_000)
  try {
    const response = await fetch(apiBase() + '/health', { signal: controller.signal })
    if (!response.ok) return false
    const body = await response.json()
    return body?.status === 'ok'
  } catch {
    return false
  } finally {
    clearTimeout(timer)
  }
}
