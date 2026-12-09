import { useState, type FormEvent } from 'react'
import { useLogin } from '../../api/account'
import { AuthLayout, Field, FormError, INPUT, PRIMARY } from './AuthLayout'

/**
 * Shown at whatever URL a signed-out visitor opened: once signed in, that
 * same URL renders the page they asked for — no `?next=` to carry around.
 */
export function LoginPage() {
  const login = useLogin()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    login.mutate({ email, password })
  }
  return (
    <AuthLayout title="Connexion" subtitle="Accès sur invitation.">
      <form onSubmit={submit} className="space-y-4">
        <Field label="E-mail">
          <input
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className={INPUT}
          />
        </Field>
        <Field label="Mot de passe">
          <input
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className={INPUT}
          />
        </Field>
        <FormError error={login.error} />
        <button type="submit" disabled={login.isPending} className={PRIMARY}>
          {login.isPending ? 'Connexion…' : 'Se connecter'}
        </button>
      </form>
    </AuthLayout>
  )
}
