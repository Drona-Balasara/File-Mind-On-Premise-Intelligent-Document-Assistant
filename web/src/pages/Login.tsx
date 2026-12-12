import { type FormEvent, useState } from 'react'
import { Navigate } from 'react-router'
import { useAuth } from '../auth'
import { Logo } from '../ui/Logo'
import { Button, Field, Island } from '../ui/sketch'

export function Login() {
  const { user, signIn } = useAuth()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  if (user) return <Navigate to="/app/documents" replace />

  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    setBusy(true)
    setError('')
    try {
      await signIn(String(form.get('email')), String(form.get('password')))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="login">
      <Island seed="login-island" className="login-island">
        <Logo />
        <h1>Sign in</h1>
        <p className="muted">Use your work email. Your documents stay on this network.</p>
        <form onSubmit={submit} className="stack">
          <Field seed="login-email" label="Email" name="email" type="email" autoComplete="username" required />
          <Field
            seed="login-password"
            label="Password"
            name="password"
            type="password"
            autoComplete="current-password"
            required
          />
          {error && (
            <p role="alert" className="error">
              {error}
            </p>
          )}
          <Button seed="login-submit" variant="primary" type="submit" disabled={busy}>
            {busy ? 'Signing in…' : 'Sign in'}
          </Button>
        </form>
      </Island>
    </main>
  )
}
