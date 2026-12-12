import { lazy, Suspense } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router'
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

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<Login />} />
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
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  )
}
