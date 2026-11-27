import { createClient, type Session, type SupabaseClient } from '@supabase/supabase-js'

// Who the backend should treat as the owner of memory, documents and history.
//
//   VITE_SUPABASE_URL + VITE_SUPABASE_ANON_KEY set  ->  Supabase Auth.
//     Every request carries `Authorization: Bearer <access token>` and the
//     user id is the Supabase auth user id. Visitors start as Supabase
//     anonymous users and can attach an email later (same id, data kept).
//     Pair with AUTH_MODE=supabase on the backend.
//
//   not set  ->  legacy anonymous mode.
//     A random UUID in localStorage, sent as `X-Session-Id`.
//     Pair with AUTH_MODE=anonymous (the backend default).
//
// The two modes are exclusive on purpose: the backend uses one resolver.

export const LEGACY_SESSION_ID_KEY = 'react-agent:session-id'

const supabaseUrl = (import.meta.env.VITE_SUPABASE_URL as string | undefined)?.trim()
const supabaseAnonKey = (import.meta.env.VITE_SUPABASE_ANON_KEY as string | undefined)?.trim()

export const authEnabled = Boolean(supabaseUrl && supabaseAnonKey)

export const supabase: SupabaseClient | null = authEnabled
  ? createClient(supabaseUrl as string, supabaseAnonKey as string, {
      auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true },
    })
  : null

// Mirrors the Supabase session so synchronous call sites (fetch headers,
// thread ids) can read it; kept current by useAuth's onAuthStateChange.
let currentSession: Session | null = null

export function setCurrentSession(session: Session | null): void {
  currentSession = session
}

export function apiBaseUrl(): string {
  const configuredUrl = (import.meta.env.VITE_API_URL as string | undefined)?.trim()
  return configuredUrl ? configuredUrl.replace(/\/$/, '') : '/api'
}

// The pre-login browser id. Created only in legacy mode; with auth enabled it
// is read so its data can be claimed once, then removed.
export function legacySessionId(): string {
  if (typeof window === 'undefined') return ''
  const existing = window.localStorage.getItem(LEGACY_SESSION_ID_KEY)
  if (existing || authEnabled) return existing ?? ''
  const id = crypto.randomUUID()
  window.localStorage.setItem(LEGACY_SESSION_ID_KEY, id)
  return id
}

export function currentUserId(): string {
  return authEnabled ? (currentSession?.user.id ?? '') : legacySessionId()
}

export function identityHeaders(): Record<string, string> {
  if (!authEnabled) return { 'X-Session-Id': legacySessionId() }
  return currentSession ? { Authorization: `Bearer ${currentSession.access_token}` } : {}
}
