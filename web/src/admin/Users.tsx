import { type FormEvent, useState } from 'react'
import { type Account, type AccountChange, admin, type Role } from '../api'
import { useAuth } from '../auth'
import { Confirm } from '../ui/Confirm'
import { Button, Field, Island } from '../ui/sketch'
import { usePoll } from './usePoll'
import './admin.css'

type Ask = { kind: 'off' | 'password'; account: Account }

export function Users() {
  const { user: me } = useAuth()
  const { data: accounts, error, reload } = usePoll(admin.users, 15000)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [role, setRole] = useState<Role>('employee')
  const [failure, setFailure] = useState('')
  const [done, setDone] = useState('')
  const [asking, setAsking] = useState<Ask | null>(null)
  const [newPassword, setNewPassword] = useState('')

  const act = async (action: () => Promise<unknown>, message: string) => {
    setFailure('')
    setDone('')
    try {
      await action()
      setDone(message)
    } catch (e) {
      setFailure((e as Error).message)
    }
    reload()
  }

  const change = (a: Account, c: AccountChange, message: string) => act(() => admin.updateUser(a.id, c), message)

  const add = (e: FormEvent) => {
    e.preventDefault()
    act(async () => {
      await admin.addUser(email.trim(), password, role)
      setEmail('')
      setPassword('')
      setRole('employee')
    }, `Added ${email.trim()}. They can sign in now.`)
  }

  const confirmed = () => {
    if (!asking) return
    const { kind, account } = asking
    setAsking(null)
    if (kind === 'off') change(account, { is_active: false }, `${account.email} is turned off and signed out.`)
    else change(account, { password: newPassword }, `${account.email} has a new password and was signed out.`)
    setNewPassword('')
  }

  return (
    <div className="stack">
      <Island seed="users-island">
        <h1>Users</h1>
        <form className="stack" onSubmit={add} aria-labelledby="add-user-title">
          <h2 id="add-user-title">Add a user</h2>
          <div className="row">
            <Field
              seed="user-email"
              label="Email"
              type="email"
              autoComplete="off"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
            <Field
              seed="user-password"
              label="First password (12 characters or more)"
              type="password"
              autoComplete="new-password"
              minLength={12}
              maxLength={128}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
            <label className="select-field">
              Role
              <select value={role} onChange={(e) => setRole(e.target.value as Role)}>
                <option value="employee">Employee</option>
                <option value="admin">Admin</option>
              </select>
            </label>
          </div>
          <div>
            <Button seed="add-user" variant="primary" type="submit">
              Add user
            </Button>
          </div>
        </form>
        {(failure || error) && (
          <p role="alert" className="error">
            {failure || error}
          </p>
        )}
        {done && (
          <p role="status" className="muted hand">
            {done}
          </p>
        )}
      </Island>

      <Island seed="accounts-island" aria-labelledby="accounts-title">
        <h2 id="accounts-title">Everyone who can sign in</h2>
        {!accounts && !error && <p className="muted">Loading…</p>}
        {accounts && (
          <div className="table-scroll">
            <table className="admin-table">
              <thead>
                <tr>
                  <th scope="col">Email</th>
                  <th scope="col">Role</th>
                  <th scope="col">Account</th>
                  <th scope="col">Added</th>
                  <th scope="col">
                    <span className="visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {accounts.map((a) => {
                  const self = a.id === me?.id
                  return (
                    <tr key={a.id}>
                      <th scope="row">
                        {a.email}
                        {self && <span className="muted"> (you)</span>}
                      </th>
                      <td>{a.role === 'admin' ? 'Admin' : 'Employee'}</td>
                      <td>
                        <span className={`state ${a.is_active ? 'state-online' : 'state-disabled'}`}>
                          {a.is_active ? 'On' : 'Off'}
                        </span>
                      </td>
                      <td>{new Date(a.created_at).toLocaleDateString()}</td>
                      <td>
                        <div className="row">
                          {!self && (
                            <Button
                              seed={`role-${a.id}`}
                              variant="quiet"
                              aria-label={`Make ${a.email} ${a.role === 'admin' ? 'an employee' : 'an admin'}`}
                              onClick={() =>
                                change(
                                  a,
                                  { role: a.role === 'admin' ? 'employee' : 'admin' },
                                  `${a.email} is now ${a.role === 'admin' ? 'an employee' : 'an admin'}.`,
                                )
                              }
                            >
                              {a.role === 'admin' ? 'Make employee' : 'Make admin'}
                            </Button>
                          )}
                          {!self &&
                            (a.is_active ? (
                              <Button
                                seed={`off-${a.id}`}
                                variant="quiet"
                                aria-label={`Turn off ${a.email}`}
                                onClick={() => setAsking({ kind: 'off', account: a })}
                              >
                                Turn off
                              </Button>
                            ) : (
                              <Button
                                seed={`on-${a.id}`}
                                variant="quiet"
                                aria-label={`Turn on ${a.email}`}
                                onClick={() => change(a, { is_active: true }, `${a.email} can sign in again.`)}
                              >
                                Turn on
                              </Button>
                            ))}
                          <Button
                            seed={`password-${a.id}`}
                            variant="quiet"
                            aria-label={`New password for ${a.email}`}
                            onClick={() => setAsking({ kind: 'password', account: a })}
                          >
                            New password
                          </Button>
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </Island>

      <Confirm
        open={asking !== null}
        title={
          asking?.kind === 'off'
            ? `Turn off ${asking.account.email}?`
            : `New password for ${asking?.account.email ?? ''}`
        }
        confirmLabel={asking?.kind === 'off' ? 'Turn off' : 'Set password'}
        tone={asking?.kind === 'off' ? 'danger' : 'primary'}
        onConfirm={() => {
          if (asking?.kind === 'password' && newPassword.length < 12) return
          confirmed()
        }}
        onCancel={() => {
          setAsking(null)
          setNewPassword('')
        }}
      >
        {asking?.kind === 'off' ? (
          <p>They are signed out everywhere and cannot sign in until you turn them on again. Their documents stay.</p>
        ) : (
          <>
            <p>They are signed out everywhere. Tell them the new password in person.</p>
            <Field
              seed="new-password"
              label="New password (12 characters or more)"
              type="password"
              autoComplete="new-password"
              minLength={12}
              maxLength={128}
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
            />
            {newPassword.length > 0 && newPassword.length < 12 && (
              <p className="muted">{12 - newPassword.length} more characters.</p>
            )}
          </>
        )}
      </Confirm>
    </div>
  )
}
