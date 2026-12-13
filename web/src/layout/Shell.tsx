import { useEffect, useState } from 'react'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router'
import { useAuth } from '../auth'
import { Logo } from '../ui/Logo'
import type { Tool } from './tools'
import { Button, Island, Sketch } from '../ui/sketch'
import './shell.css'

const HINT_KEY = 'filemind.hint.dismissed'

function typing(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null
  return !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))
}

export function Shell({ tools, area }: { tools: Tool[]; area: 'app' | 'admin' }) {
  const { user } = useAuth()
  const navigate = useNavigate()
  const onBoard = useLocation().pathname.endsWith('/board')
  const [hint, setHint] = useState(() => !localStorage.getItem(HINT_KEY))

  // Tool shortcuts, as on a whiteboard toolbar: 1, 2, 3... (never while typing).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || typing(e.target)) return
      if (window.location.pathname.endsWith('/board')) return // Excalidraw's own tool keys
      const tool = tools.find((t) => t.key === e.key)
      if (tool) {
        e.preventDefault()
        navigate(tool.to)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [navigate, tools])

  const dismissHint = () => {
    localStorage.setItem(HINT_KEY, '1')
    setHint(false)
  }

  return (
    <div className="shell">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <header className="topbar">
        <Island seed="logo-island" className="topbar-island">
          <Logo />
        </Island>
        <Sketch
          as="nav"
          seed={`toolbar-${area}`}
          roughness={1.2}
          className={`island toolbar toolbar-${area}`}
          aria-label={area === 'admin' ? 'Admin' : 'Main'}
        >
          <ul>
            {tools.map((t) => (
              <li key={t.to}>
                <NavLink to={t.to} className="tool" aria-keyshortcuts={t.key} title={`${t.label} (${t.key})`}>
                  <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" focusable="false">
                    <path d={t.icon} />
                  </svg>
                  <span>{t.label}</span>
                  <kbd aria-hidden="true">{t.key}</kbd>
                </NavLink>
              </li>
            ))}
          </ul>
        </Sketch>
        <Island seed="account-island" className="topbar-island account">
          <span className="account-email" title={user?.email}>
            {user?.email}
          </span>
          {user?.role === 'admin' &&
            (area === 'app' ? (
              <Link className="area-switch hand" to="/admin">
                Admin
              </Link>
            ) : (
              <Link className="area-switch hand" to="/app">
                My documents
              </Link>
            ))}
          <Button seed="sign-out" variant="quiet" onClick={() => navigate('/signout')}>
            Sign out
          </Button>
        </Island>
      </header>
      {hint && area === 'app' && !onBoard && (
        <aside className="hint" aria-label="Getting started">
          <svg className="hint-arrow" viewBox="0 0 60 50" aria-hidden="true" focusable="false">
            <path d="M48 46 C40 30 28 18 10 8 M10 8 L22 8 M10 8 L14 19" />
          </svg>
          <p className="hand">
            Add a document, then ask about it.
            <span className="keys-only">
              <br />
              Press 1, 2 or 3 to switch tools.
            </span>
          </p>
          <Button seed="hint-ok" variant="quiet" onClick={dismissHint}>
            Got it
          </Button>
        </aside>
      )}
      <main id="main" className={onBoard ? 'main main-wide' : 'main'} tabIndex={-1}>
        <Outlet />
      </main>
    </div>
  )
}
