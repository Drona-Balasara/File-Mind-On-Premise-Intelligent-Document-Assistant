import { lazy, Suspense, useEffect, useRef } from 'react'
import { createBrowserRouter, createRoutesFromElements, Navigate, Route, RouterProvider } from 'react-router'
import { AuthProvider, useAuth } from './auth'
import { Shell } from './layout/Shell'
import { Ask } from './pages/Ask'
import { Documents } from './pages/Documents'
import { History } from './pages/History'
import { Login } from './pages/Login'

const Board = lazy(() => import('./pages/Board'))

function RequireUser() {
  const { user } = useAuth()
  if (user === undefined) return <p className="loading hand">Opening your whiteboard…</p>
  return user ? <Shell /> : <Navigate to="/login" replace />
}

/** Signing out is a page, so a board with unsaved edits holds it back like any link, and its
 *  last save leaves (with the access token) before sign-out drops the token. */
function SignOut() {
  const { user, signOut } = useAuth()
  const started = useRef(false)
  useEffect(() => {
    if (started.current) return
    started.current = true
    signOut()
  }, [signOut])
  return user === null ? <Navigate to="/login" replace /> : <p className="loading hand">Signing out…</p>
}

// A data router: only it lets a page hold back navigation (the board, with unsaved edits).
const router = createBrowserRouter(
  createRoutesFromElements(
    <>
      <Route path="/login" element={<Login />} />
      <Route path="/signout" element={<SignOut />} />
      <Route path="/app" element={<RequireUser />}>
        <Route index element={<Navigate to="documents" replace />} />
        <Route path="documents" element={<Documents />} />
        <Route
          path="documents/:id/board"
          element={
            <Suspense fallback={<p className="muted hand">Opening the board…</p>}>
              <Board />
            </Suspense>
          }
        />
        <Route path="ask" element={<Ask />} />
        <Route path="history" element={<History />} />
      </Route>
      <Route path="*" element={<Navigate to="/app/documents" replace />} />
    </>,
  ),
)

export default function App() {
  return (
    <AuthProvider>
      <RouterProvider router={router} />
    </AuthProvider>
  )
}
