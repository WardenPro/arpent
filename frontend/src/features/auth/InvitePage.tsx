import { useState, type FormEvent } from 'react'
import { useParams } from 'react-router'
import { useInvite, useRegister } from '../../api/account'
import { AuthLayout, Field, FormError, INPUT, PRIMARY } from './AuthLayout'

const MIN_PASSWORD = 10

/** `/invitation/:token` — create an account from an invite link. */
export function InvitePage() {
  const { token = '' } = useParams()
  const invite = useInvite(token)
  const register = useRegister()
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [password, setPassword] = useState('')

  if (invite.isPending) return <AuthLayout title="Invitation">{null}</AuthLayout>
  if (invite.isError) {
    return (
      <AuthLayout
        title="Invitation invalide"
        subtitle="Ce lien a expiré ou a déjà servi. Demandez-en un nouveau à la personne qui vous a invité."
      >
        {null}
      </AuthLayout>
    )
  }
  const reserved = invite.data.email
  const submit = (e: FormEvent) => {
    e.preventDefault()
    // On success the shell replaces this page and sends the URL to /annonces.
    register.mutate({ token, email: reserved ?? email, name, password })
  }
  return (
    <AuthLayout title="Créer votre compte" subtitle="Vous avez été invité à rejoindre Arpent.">
      <form onSubmit={submit} className="space-y-4">
        <Field label="E-mail">
          <input
            type="email"
            autoComplete="username"
            required
            readOnly={!!reserved}
            value={reserved ?? email}
            onChange={(e) => setEmail(e.target.value)}
            className={INPUT}
          />
        </Field>
        <Field label="Prénom ou pseudo">
          <input
            autoComplete="nickname"
            maxLength={80}
            value={name}
            onChange={(e) => setName(e.target.value)}
            className={INPUT}
          />
        </Field>
        <Field label={`Mot de passe (${MIN_PASSWORD} caractères minimum)`}>
          <input
            type="password"
            autoComplete="new-password"
            required
            minLength={MIN_PASSWORD}
            maxLength={256}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className={INPUT}
          />
        </Field>
        <FormError error={register.error} />
        <button type="submit" disabled={register.isPending} className={PRIMARY}>
          Créer mon compte
        </button>
      </form>
    </AuthLayout>
  )
}
