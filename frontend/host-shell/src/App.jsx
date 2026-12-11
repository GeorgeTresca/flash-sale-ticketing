import { Component, lazy, Suspense, useEffect, useState } from 'react'
import { io } from 'socket.io-client'
import './App.css'

const API_BASE = 'http://localhost:8080'
const EventCatalog = lazy(() => import('mfe_events/EventCatalog'))
const MyTickets = lazy(() => import('mfe_tickets/MyTickets'))

class RemoteBoundary extends Component {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  componentDidCatch(error) {
    console.error('Could not load a federated micro-frontend:', error)
  }

  render() {
    if (this.state.failed) {
      return (
        <div className="remote-error" role="alert">
          This section could not be loaded. Check that the frontend containers are running.
        </div>
      )
    }

    return this.props.children
  }
}

function getStoredUser() {
  const savedUser = localStorage.getItem('ticketing_user')
  if (!savedUser) return null

  try {
    return JSON.parse(savedUser)
  } catch {
    localStorage.removeItem('ticketing_user')
    return null
  }
}

async function getErrorMessage(response) {
  const body = await response.json().catch(() => null)
  return body?.detail || body?.message || `Request failed (${response.status})`
}

function App() {
  const [token, setToken] = useState(() => localStorage.getItem('ticketing_token') || '')
  const [user, setUser] = useState(getStoredUser)
  const [authMode, setAuthMode] = useState('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [fullName, setFullName] = useState('')
  const [authError, setAuthError] = useState('')
  const [authBusy, setAuthBusy] = useState(false)
  const [activeView, setActiveView] = useState('events')
  const [connection, setConnection] = useState('connecting')
  const [replica, setReplica] = useState('')
  const [toasts, setToasts] = useState([])
  const [socket] = useState(() =>
    io(API_BASE, {
      path: '/socket.io/',
      transports: ['websocket'],
      autoConnect: false,
      reconnection: true,
    }),
  )

  useEffect(() => {
    const addToast = (message) => {
      const id = `${Date.now()}-${Math.random()}`
      setToasts((current) => [...current, { id, message }].slice(-4))
      window.setTimeout(
        () => setToasts((current) => current.filter((toast) => toast.id !== id)),
        5000,
      )
    }
    const onConnect = () => {
      setConnection('connected')
      socket.emit('get_server_info', (info) => {
        setReplica(info?.replica || 'unknown replica')
      })
    }
    const onDisconnect = () => setConnection('disconnected')
    const onConnectError = () => setConnection('disconnected')
    const onSeatUpdate = (event) => {
      if (event.status === 'LOCKED') {
        addToast(`Seat ${event.seat_number || ''} was just reserved`)
      }
    }
    const onTicketIssued = (event) => {
      addToast(`A ticket was issued for ${event.event_title || 'an event'}`)
    }

    socket.on('connect', onConnect)
    socket.on('disconnect', onDisconnect)
    socket.on('connect_error', onConnectError)
    socket.on('seat_update', onSeatUpdate)
    socket.on('ticket_issued', onTicketIssued)
    socket.connect()

    return () => {
      socket.off('connect', onConnect)
      socket.off('disconnect', onDisconnect)
      socket.off('connect_error', onConnectError)
      socket.off('seat_update', onSeatUpdate)
      socket.off('ticket_issued', onTicketIssued)
      socket.disconnect()
    }
  }, [socket])

  useEffect(() => {
    if (!token) return

    fetch(`${API_BASE}/api/auth/verify`, {
      headers: { Authorization: `Bearer ${token}` },
    }).then((response) => {
      if (response.status === 401) {
        localStorage.removeItem('ticketing_token')
        localStorage.removeItem('ticketing_user')
        setToken('')
        setUser(null)
      }
    }).catch(() => {
      setAuthError('Could not verify the saved session. The API may be unavailable.')
    })
  }, [token])

  const clearError = () => setAuthError('')

  async function submitAuth(event) {
    event.preventDefault()
    setAuthError('')
    setAuthBusy(true)

    try {
      const endpoint = authMode === 'login' ? 'login' : 'register'
      const payload = { email, password }
      if (authMode === 'register') payload.full_name = fullName

      const response = await fetch(`${API_BASE}/api/auth/${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
      if (!response.ok) throw new Error(await getErrorMessage(response))

      const result = await response.json()
      localStorage.setItem('ticketing_token', result.access_token)
      localStorage.setItem('ticketing_user', JSON.stringify(result.user))
      setToken(result.access_token)
      setUser(result.user)
      setPassword('')
    } catch (error) {
      setAuthError(error.message || 'Authentication failed.')
    } finally {
      setAuthBusy(false)
    }
  }

  function signOut() {
    localStorage.removeItem('ticketing_token')
    localStorage.removeItem('ticketing_user')
    setToken('')
    setUser(null)
  }

  return (
    <div className="shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="Encore home">
          <span className="brand-mark">e</span>
          <span>encore<span className="brand-period">.</span></span>
        </a>
        <nav className="main-nav" aria-label="Main navigation">
          <button
            className={activeView === 'events' ? 'nav-link active' : 'nav-link'}
            onClick={() => setActiveView('events')}
          >
            Discover
          </button>
          <button
            className={activeView === 'tickets' ? 'nav-link active' : 'nav-link'}
            onClick={() => setActiveView('tickets')}
          >
            My tickets
          </button>
        </nav>
        <div className="account-area">
          <span className={`connection-pill ${connection}`}>
            <span className="connection-dot" />
            {connection === 'connected' ? 'Live' : 'Reconnecting'}
          </span>
          <span className="replica-label">
            {replica ? `via ${replica}` : 'connecting to live updates'}
          </span>
          {user ? (
            <div className="user-chip">
              <span className="user-avatar">{user.full_name?.[0] || user.email?.[0] || 'U'}</span>
              <span className="user-name">{user.full_name || user.email}</span>
              <button className="text-button" onClick={signOut}>Sign out</button>
            </div>
          ) : (
            <button
              className="sign-in-link"
              onClick={() => document.getElementById('account-panel')?.scrollIntoView({ behavior: 'smooth' })}
            >
              Sign in
            </button>
          )}
        </div>
      </header>

      <main>
        <section className="hero">
          <div className="hero-copy">
            <div className="eyebrow"><span className="eyebrow-line" /> THE FRONT ROW STARTS HERE</div>
            <h1>Make a night<br />of <em>something.</em></h1>
            <p>Find your next unforgettable moment. The best seats go fast.</p>
            <button className="hero-cta" onClick={() => document.getElementById('event-catalog')?.scrollIntoView({ behavior: 'smooth' })}>
              Explore events <span aria-hidden="true">↓</span>
            </button>
          </div>
          <div className="hero-art" aria-label="Abstract concert lights" role="img">
            <div className="art-glow" />
            <div className="art-disc disc-one" />
            <div className="art-disc disc-two" />
            <div className="art-beam beam-one" />
            <div className="art-beam beam-two" />
            <div className="art-caption"><span>LIVE</span><span>CURATED · LIVE</span></div>
          </div>
        </section>

        {!user && (
          <section className="account-panel" id="account-panel">
            <div className="account-intro">
              <span className="section-kicker">YOUR TICKETS, ALL IN ONE PLACE</span>
              <h2>{authMode === 'login' ? 'Welcome back.' : 'Join the crowd.'}</h2>
              <p>Sign in to reserve seats and keep your tickets close.</p>
            </div>
            <form className="auth-form" onSubmit={submitAuth}>
              <div className="auth-tabs">
                <button type="button" className={authMode === 'login' ? 'auth-tab selected' : 'auth-tab'} onClick={() => { setAuthMode('login'); clearError() }}>Sign in</button>
                <button type="button" className={authMode === 'register' ? 'auth-tab selected' : 'auth-tab'} onClick={() => { setAuthMode('register'); clearError() }}>Create account</button>
              </div>
              {authMode === 'register' && (
                <label className="field">
                  <span>Full name</span>
                  <input value={fullName} onChange={(event) => setFullName(event.target.value)} autoComplete="name" required />
                </label>
              )}
              <label className="field">
                <span>Email address</span>
                <input type="email" value={email} onChange={(event) => setEmail(event.target.value)} autoComplete="email" required />
              </label>
              <label className="field">
                <span>Password</span>
                <input type="password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete={authMode === 'login' ? 'current-password' : 'new-password'} minLength={8} required />
              </label>
              {authError && <p className="form-error" role="alert">{authError}</p>}
              <button className="primary-button auth-submit" type="submit" disabled={authBusy}>
                {authBusy ? 'Please wait…' : authMode === 'login' ? 'Sign in' : 'Create account'}
                <span aria-hidden="true">↗</span>
              </button>
              <button className="demo-button" type="button" onClick={() => { setEmail('demo@soa.edu'); setPassword('Pass123!'); clearError() }}>
                Fill demo user <span>demo@soa.edu</span>
              </button>
            </form>
          </section>
        )}

        <section className="content-section" id="event-catalog">
          <div className="content-heading">
            <div>
              <span className="section-kicker">CURATED FOR YOUR CALENDAR</span>
              <h2>{activeView === 'events' ? 'Upcoming events' : 'Your tickets'}</h2>
            </div>
            <div className="view-switch" role="tablist" aria-label="Ticketing sections">
              <button role="tab" aria-selected={activeView === 'events'} className={activeView === 'events' ? 'view-tab selected' : 'view-tab'} onClick={() => setActiveView('events')}>Explore</button>
              <button role="tab" aria-selected={activeView === 'tickets'} className={activeView === 'tickets' ? 'view-tab selected' : 'view-tab'} onClick={() => setActiveView('tickets')}>Tickets</button>
            </div>
          </div>
          <RemoteBoundary key={activeView}>
            <Suspense fallback={<div className="remote-loading">Loading your experience…</div>}>
              {activeView === 'events'
                ? <EventCatalog token={token} user={user} socket={socket} />
                : <MyTickets token={token} user={user} socket={socket} />}
            </Suspense>
          </RemoteBoundary>
        </section>
      </main>

      <footer className="footer">
        <a className="brand footer-brand" href="/"><span className="brand-mark">e</span><span>encore<span className="brand-period">.</span></span></a>
        <span>Good nights. Great seats.</span>
        <span className="footer-live"><span className="connection-dot" /> LIVE INVENTORY</span>
      </footer>

      <div className="toast-stack" aria-live="polite">
        {toasts.map((toast) => <div className="toast" key={toast.id}><span className="toast-icon">✦</span>{toast.message}</div>)}
      </div>
    </div>
  )
}

export default App
