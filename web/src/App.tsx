import { lazy, Suspense, useEffect, useRef } from 'react'
import { createBrowserRouter, createRoutesFromElements, Navigate, Route, RouterProvider } from 'react-router'
import { Audit } from './admin/Audit'
import { Dashboard } from './admin/Dashboard'
import { Models } from './admin/Models'
import { Tasks } from './admin/Tasks'
import { Users } from './admin/Users'
import { Workers } from './admin/Workers'
import { AuthProvider, useAuth } from './auth'
import { Shell } from './layout/Shell'
import { ADMIN_TOOLS, APP_TOOLS } from './layout/tools'
import { Ask } from './pages/Ask'
import { Documents } from './pages/Documents'
import { History } from './pages/History'
import { Login } from './pages/Login'

const Board = lazy(() => import('./pages/Board'))
const ClusterMap = lazy(() => import('./admin/ClusterMap'))

function RequireUser() {
  const { user } = useAuth()
  if (user === undefined) return <p className="loading hand">Opening your whiteboard…</p>
  return user ? <Shell tools={APP_TOOLS} area="app" /> : <Navigate to="/login" replace />
}

/** Hides the admin pages from employees. The server enforces the role on every admin call. */
function RequireAdmin() {
  const { user } = useAuth()
  if (user === undefined) return <p className="loading hand">Opening the control room…</p>
  if (!user) return <Navigate to="/login" replace />
  if (user.role !== 'admin') return <Navigate to="/app/documents" replace />
  return <Shell tools={ADMIN_TOOLS} area="admin" />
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
      <Route path="/admin" element={<RequireAdmin />}>
        <Route index element={<Navigate to="dashboard" replace />} />
        <Route path="dashboard" element={<Dashboard />} />
        <Route
          path="cluster"
          element={
            <Suspense fallback={<p className="muted hand">Drawing the cluster…</p>}>
              <ClusterMap />
            </Suspense>
          }
        />
        <Route path="workers" element={<Workers />} />
        <Route path="tasks" element={<Tasks />} />
        <Route path="users" element={<Users />} />
        <Route path="models" element={<Models />} />
        <Route path="audit" element={<Audit />} />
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
