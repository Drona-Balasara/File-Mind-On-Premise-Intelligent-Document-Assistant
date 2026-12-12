import { createContext, type ReactNode, useContext, useEffect, useState } from 'react'
import * as api from './api'

type Auth = {
  /** undefined while the saved session is being restored. */
  user: api.User | null | undefined
  signIn: (email: string, password: string) => Promise<void>
  signOut: () => Promise<void>
}

const AuthContext = createContext<Auth | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<api.User | null | undefined>(undefined)

  useEffect(() => {
    api.whenSignedOut(() => setUser(null))
    // A reload keeps no token: the refresh cookie restores the session, if there is one.
    api
      .refresh()
      .then((ok) => (ok ? api.me() : null))
      .then(setUser, () => setUser(null))
  }, [])

  const value: Auth = {
    user,
    signIn: async (email, password) => setUser(await api.login(email, password)),
    signOut: async () => {
      await api.logout()
      setUser(null)
    },
  }
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components -- the hook belongs with its provider
export function useAuth(): Auth {
  const auth = useContext(AuthContext)
  if (!auth) throw new Error('useAuth outside AuthProvider')
  return auth
}
