import { useCallback, useEffect, useState } from 'react'
import type { Session } from '@supabase/supabase-js'
import {
  LEGACY_SESSION_ID_KEY,
  apiBaseUrl,
  authEnabled,
  setCurrentSession,
  supabase,
} from '../lib/identity'

// disabled   -> no Supabase config; legacy X-Session-Id mode
// loading    -> restoring or creating a session
// guest      -> Supabase anonymous user (no email yet)
// signed-in  -> user with a confirmed email
// signed-out -> no session and anonymous sign-in is unavailable: show the form
export type AuthStatus = 'disabled' | 'loading' | 'guest' | 'signed-in' | 'signed-out'

export type AuthState = {
  status: AuthStatus
  userId: string
  email: string | null
  notice: string | null
  error: string | null
  sendMagicLink: (email: string) => Promise<void>
  signOut: () => Promise<void>
}

function statusFor(session: Session | null): AuthStatus {
  if (!session) return 'signed-out'
  return session.user.is_anonymous ? 'guest' : 'signed-in'
}

// Moves run history, documents and memories created under the pre-login
// browser id to this user, once. The backend refuses ids that belong to a
// registered user, and the local id is dropped after a successful claim so the
// same data cannot be pulled into a second account later.
async function claimLegacySession(session: Session): Promise<void> {
  const legacy = window.localStorage.getItem(LEGACY_SESSION_ID_KEY)
  if (!legacy || legacy === session.user.id) return
  try {
    const response = await fetch(`${apiBaseUrl()}/auth/claim`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${session.access_token}`,
      },
      body: JSON.stringify({ legacy_session_id: legacy }),
    })
    if (response.ok || response.status === 403 || response.status === 400) {
      window.localStorage.removeItem(LEGACY_SESSION_ID_KEY)
    }
  } catch {
    // Network failure: keep the legacy id and retry on the next session event.
  }
}

export function useAuth(): AuthState {
  const [session, setSession] = useState<Session | null>(null)
  const [status, setStatus] = useState<AuthStatus>(authEnabled ? 'loading' : 'disabled')
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!supabase) return undefined
    const client = supabase
    let active = true

    async function startGuestSession(): Promise<void> {
      const { error: signInError } = await client.auth.signInAnonymously()
      if (signInError && active) {
        setStatus('signed-out')
        setError(null)
      }
    }

    const { data } = client.auth.onAuthStateChange((event, nextSession) => {
      setCurrentSession(nextSession)
      if (!active) return
      setSession(nextSession)
      if (nextSession) {
        setStatus(statusFor(nextSession))
        // Supabase warns against awaiting its own calls inside this callback;
        // defer side effects to the next tick.
        window.setTimeout(() => void claimLegacySession(nextSession), 0)
        return
      }
      if (event === 'INITIAL_SESSION' || event === 'SIGNED_OUT') {
        setStatus('loading')
        window.setTimeout(() => void startGuestSession(), 0)
      }
    })

    return () => {
      active = false
      data.subscription.unsubscribe()
    }
  }, [])

  const sendMagicLink = useCallback(
    async (email: string): Promise<void> => {
      if (!supabase) return
      const address = email.trim()
      if (!address) return
      setError(null)
      setNotice(null)
      const redirectTo = window.location.origin
      // A guest attaching an email keeps the same user id (and its data).
      if (session?.user.is_anonymous) {
        const { error: updateError } = await supabase.auth.updateUser(
          { email: address },
          { emailRedirectTo: redirectTo },
        )
        if (!updateError) {
          setNotice(`Check ${address} to confirm your email. Your history stays with you.`)
          return
        }
        if (updateError.code !== 'email_exists') {
          setError(updateError.message)
          return
        }
        // The email already has an account: sign in to it instead. This
        // device's guest data stays with the guest user.
      }
      const { error: otpError } = await supabase.auth.signInWithOtp({
        email: address,
        options: { emailRedirectTo: redirectTo },
      })
      if (otpError) {
        setError(otpError.message)
        return
      }
      setNotice(`Check ${address} for a sign-in link.`)
    },
    [session],
  )

  const signOut = useCallback(async (): Promise<void> => {
    if (!supabase) return
    setNotice(null)
    setError(null)
    await supabase.auth.signOut()
  }, [])

  return {
    status,
    userId: session?.user.id ?? '',
    email: session?.user.email ?? null,
    notice,
    error,
    sendMagicLink,
    signOut,
  }
}
