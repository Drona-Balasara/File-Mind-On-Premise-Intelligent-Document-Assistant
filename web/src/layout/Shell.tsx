import { useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router'
import { useAuth } from '../auth'
import { Logo } from '../ui/Logo'
import { Button, Island, Sketch } from '../ui/sketch'
import './shell.css'

const TOOLS = [
  { to: '/app/documents', label: 'Documents', key: '1', icon: 'M5 3h10l4 4v14H5z M15 3v4h4 M8 12h8 M8 16h8' },
  { to: '/app/ask', label: 'Ask', key: '2', icon: 'M4 5h16v11H9l-4 4v-4H4z M9 9.5h6 M9 12.5h4' },
  { to: '/app/history', label: 'History', key: '3', icon: 'M12 4a8 8 0 1 1-8 8 M12 8v4l3 2 M4 6v4h4' },
]

const HINT_KEY = 'filemind.hint.dismissed'

function typing(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null
  return !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))
}

export function Shell() {
  const { user } = useAuth()
  const navigate = useNavigate()
  const onBoard = useLocation().pathname.endsWith('/board')
  const [hint, setHint] = useState(() => !localStorage.getItem(HINT_KEY))

  // Tool shortcuts, as on a whiteboard toolbar: 1, 2, 3 (never while typing).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || typing(e.target)) return
      if (window.location.pathname.endsWith('/board')) return // Excalidraw's own tool keys
      const tool = TOOLS.find((t) => t.key === e.key)
      if (tool) {
        e.preventDefault()
        navigate(tool.to)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [navigate])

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
        <Sketch as="nav" seed="toolbar" roughness={1.2} className="island toolbar" aria-label="Main">
          <ul>
            {TOOLS.map((t) => (
              <li key={t.to}>
                <NavLink to={t.to} className="tool" aria-keyshortcuts={t.key}>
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
          <Button seed="sign-out" variant="quiet" onClick={() => navigate('/signout')}>
            Sign out
          </Button>
        </Island>
      </header>
      {hint && !onBoard && (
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
