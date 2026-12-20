import type { ReactNode } from 'react'

export function AuthLayout({
  title,
  subtitle,
  children,
}: {
  title: string
  subtitle?: string
  children: ReactNode
}) {
  return (
    <main className="auth-page flex min-h-full items-center justify-center px-4 py-12">
      <div className="w-full max-w-sm">
        <p className="flex items-center gap-2 text-sm font-semibold tracking-tight">
          <img src="/favicon.svg" alt="" width={20} height={20} />
          Arpent
        </p>
        <h1 className="mt-6 text-2xl font-semibold tracking-tight">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-muted">{subtitle}</p>}
        <div className="mt-6">{children}</div>
      </div>
    </main>
  )
}

export const INPUT = 'mt-1 w-full rounded-md border border-line bg-panel px-3 py-2 text-sm'
export const PRIMARY =
  'w-full rounded-md bg-accent-strong px-3 py-2 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-60'

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block text-sm">
      <span className="text-muted">{label}</span>
      {children}
    </label>
  )
}

const MIN_PASSWORD = 10

export function NewPasswordField({
  label = 'Mot de passe',
  value,
  onChange,
}: {
  label?: string
  value: string
  onChange: (value: string) => void
}) {
  return (
    <Field label={`${label} (${MIN_PASSWORD} caractères minimum)`}>
      <input
        type="password"
        autoComplete="new-password"
        required
        minLength={MIN_PASSWORD}
        maxLength={256}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={INPUT}
      />
    </Field>
  )
}

export function FormError({ error }: { error: Error | null }) {
  if (!error) return null
  return (
    <p role="alert" className="text-sm text-accent-fg">
      {error.message.charAt(0).toUpperCase() + error.message.slice(1)}
    </p>
  )
}
