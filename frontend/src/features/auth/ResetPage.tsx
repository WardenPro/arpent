import { useState, type FormEvent } from 'react'
import { useParams } from 'react-router'
import { useReset, useApplyReset } from '../../api/account'
import { AuthLayout, Field, FormError, INPUT, NewPasswordField, PRIMARY } from './AuthLayout'

/** `/reinitialiser/:token` — a new password from the link an admin made. */
export function ResetPage() {
  const { token = '' } = useParams()
  const reset = useReset(token)
  const apply = useApplyReset()
  const [password, setPassword] = useState('')

  if (reset.isPending) return <AuthLayout title="Nouveau mot de passe">{null}</AuthLayout>
  if (reset.isError) {
    return (
      <AuthLayout
        title="Lien invalide"
        subtitle="Ce lien a expiré ou a déjà servi. Demandez-en un nouveau à l’administrateur."
      >
        {null}
      </AuthLayout>
    )
  }
  const submit = (e: FormEvent) => {
    e.preventDefault()
    // On success the shell replaces this page (signed in with the new password).
    apply.mutate({ token, password })
  }
  return (
    <AuthLayout
      title="Nouveau mot de passe"
      subtitle="Toutes les sessions ouvertes sur ce compte seront fermées."
    >
      <form onSubmit={submit} className="space-y-4">
        <Field label="E-mail">
          <input
            type="email"
            autoComplete="username"
            readOnly
            value={reset.data.email}
            className={INPUT}
          />
        </Field>
        <NewPasswordField value={password} onChange={setPassword} />
        <FormError error={apply.error} />
        <button type="submit" disabled={apply.isPending} className={PRIMARY}>
          Enregistrer et me connecter
        </button>
      </form>
    </AuthLayout>
  )
}
