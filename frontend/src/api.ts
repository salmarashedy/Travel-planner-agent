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

export async function sendChat(sessionId: string, message: string): Promise<ChatResponse> {
  const base = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/+$/, '')
  const response = await fetch(base + '/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, message }),
  })
  if (response.status === 422) throw new Error('Please enter a message between 1 and 1,000 characters.')
  if (!response.ok) throw new Error('The travel planner is unavailable. Please try again.')
  const data: ChatResponse = await response.json()
  if (typeof data.reply !== 'string' || !Array.isArray(data.hotels) ||
      !['collecting', 'confirmed', 'error'].includes(data.status)) {
    throw new Error('The planner returned an unexpected response.')
  }
  return data
}
