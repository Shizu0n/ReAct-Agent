import { useState } from 'react'
import type { FormEvent } from 'react'
import { LogOut, Mail, UserRound } from 'lucide-react'
import type { AuthState } from '../hooks/useAuth'

function EmailForm({ auth, label }: { auth: AuthState; label: string }) {
  const [email, setEmail] = useState('')
  const [sending, setSending] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    if (sending) return
    setSending(true)
    try {
      await auth.sendMagicLink(email)
    } finally {
      setSending(false)
    }
  }

  return (
    <form onSubmit={(event) => void submit(event)} className="flex flex-col gap-2">
      <label className="sr-only" htmlFor="account-email">
        Email
      </label>
      <input
        id="account-email"
        type="email"
        required
        autoComplete="email"
        placeholder="you@example.com"
        value={email}
        onChange={(event) => setEmail(event.target.value)}
        className="rounded-lg border border-[var(--border-default)] bg-[var(--bg-primary)] px-3 py-2 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-border)] focus:outline-none"
      />
      <button
        type="submit"
        disabled={sending}
        className="flex items-center justify-center gap-2 rounded-lg border border-[var(--accent-border)] bg-[var(--bg-elevated)] px-3 py-2 text-sm text-[var(--text-primary)] transition hover:bg-[var(--bg-tertiary)] disabled:cursor-not-allowed disabled:opacity-50"
      >
        <Mail className="h-4 w-4 text-[var(--accent-text)]" />
        {sending ? 'Sending…' : label}
      </button>
      {auth.notice ? <p className="text-xs text-[var(--text-secondary)]">{auth.notice}</p> : null}
      {auth.error ? <p className="text-xs text-[var(--error)]">{auth.error}</p> : null}
    </form>
  )
}

// Sidebar block: who you are, and how to keep your history across devices.
export function AccountPanel({ auth }: { auth: AuthState }) {
  const [open, setOpen] = useState(false)
  if (auth.status === 'disabled' || auth.status === 'loading' || auth.status === 'signed-out') {
    return null
  }

  const signedIn = auth.status === 'signed-in'
  return (
    <div className="mt-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-tertiary)] p-3 text-sm">
      <div className="flex items-center gap-2 text-[var(--text-secondary)]">
        <UserRound className="h-4 w-4 shrink-0" />
        <span className="truncate" title={auth.email ?? undefined}>
          {signedIn ? auth.email : 'Guest session'}
        </span>
        {signedIn ? (
          <button
            type="button"
            onClick={() => void auth.signOut()}
            aria-label="Sign out"
            title="Sign out"
            className="ml-auto rounded p-1 text-[var(--text-tertiary)] transition hover:text-[var(--text-primary)]"
          >
            <LogOut className="h-3.5 w-3.5" />
          </button>
        ) : null}
      </div>
      {!signedIn ? (
        open ? (
          <div className="mt-3">
            <EmailForm auth={auth} label="Email me a link" />
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setOpen(true)}
            className="mt-2 text-xs text-[var(--accent-text)] hover:underline"
          >
            Save your history with an email
          </button>
        )
      ) : null}
    </div>
  )
}

// Shown in place of chat and history when there is no session and guest
// sessions are turned off (or still starting).
export function AuthGate({ auth }: { auth: AuthState }) {
  if (auth.status === 'loading') {
    return (
      <div className="flex min-h-screen items-center justify-center text-sm text-[var(--text-tertiary)]">
        Starting your session…
      </div>
    )
  }
  return (
    <div className="flex min-h-screen items-center justify-center px-4">
      <div className="w-full max-w-sm rounded-xl border border-[var(--border-default)] bg-[var(--bg-secondary)] p-6">
        <h1 className="mb-1 text-base font-semibold text-[var(--text-primary)]">Sign in to chat</h1>
        <p className="mb-4 text-sm text-[var(--text-secondary)]">
          Your conversations, documents and memories are kept under your account.
        </p>
        <EmailForm auth={auth} label="Email me a sign-in link" />
      </div>
    </div>
  )
}
