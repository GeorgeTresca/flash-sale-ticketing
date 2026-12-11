import { useEffect, useState } from 'react'
import './App.css'

const API_BASE = 'http://localhost:8080'

async function getErrorMessage(response) {
  const body = await response.json().catch(() => null)
  return body?.detail || body?.message || `Request failed (${response.status})`
}

async function fetchTickets(token) {
  const response = await fetch(`${API_BASE}/api/bookings/my-tickets`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!response.ok) throw new Error(await getErrorMessage(response))
  const result = await response.json()
  return result.filter((ticket) => ticket.status === 'paid' && ticket.qr_code)
}

function formatTime(value) {
  return new Date(value).toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  })
}

export default function MyTickets({ token = '', user = null, socket = null }) {
  const [ticketResponse, setTicketResponse] = useState({ token: '', tickets: [] })
  const [ticketError, setTicketError] = useState({ token: '', message: '' })
  const [activity, setActivity] = useState([])
  const tickets = ticketResponse.token === token ? ticketResponse.tickets : []
  const error = ticketError.token === token ? ticketError.message : ''
  const loading = Boolean(token) && ticketResponse.token !== token && !error

  useEffect(() => {
    if (!token) return undefined

    let active = true
    fetchTickets(token)
      .then((result) => {
        if (!active) return
        setTicketResponse({ token, tickets: result })
        setTicketError({ token: '', message: '' })
      })
      .catch((requestError) => {
        if (active) {
          setTicketError({
            token,
            message: requestError.message || 'Could not load your tickets.',
          })
        }
      })

    return () => { active = false }
  }, [token])

  useEffect(() => {
    if (!socket) return undefined

    const onTicketIssued = (event) => {
      const item = {
        id: `${event.booking_id || 'ticket'}-${Date.now()}`,
        title: event.event_title || 'A live event',
        seat: event.seat_number,
        receivedAt: new Date().toISOString(),
      }
      setActivity((current) => [item, ...current].slice(0, 8))
      if (!token) return
      fetchTickets(token)
        .then((result) => {
          setTicketResponse({ token, tickets: result })
          setTicketError({ token: '', message: '' })
        })
        .catch((requestError) => {
          setTicketError({
            token,
            message: requestError.message || 'Could not load your tickets.',
          })
        })
    }
    socket.on('ticket_issued', onTicketIssued)
    return () => socket.off('ticket_issued', onTicketIssued)
  }, [socket, token])

  return (
    <div className="tickets-mfe">
      <div className="tickets-layout">
        <section className="ticket-list-panel">
          {!token ? (
            <div className="tickets-empty">
              <span className="ticket-empty-icon">⌑</span>
              <h3>Your next great night is waiting.</h3>
              <p>Sign in to see your confirmed tickets and QR codes here.</p>
            </div>
          ) : loading ? (
            <div className="tickets-empty">Loading your tickets…</div>
          ) : error ? (
            <div className="tickets-error" role="alert">{error}</div>
          ) : tickets.length === 0 ? (
            <div className="tickets-empty">
              <span className="ticket-empty-icon">⌑</span>
              <h3>No confirmed tickets yet.</h3>
              <p>Once checkout completes, your ticket and entry QR code will appear here.</p>
            </div>
          ) : (
            <div className="ticket-cards">
              {tickets.map((ticket) => (
                <article className="ticket-card" key={ticket.booking_id}>
                  <div className="ticket-main">
                    <div className="ticket-card-top">
                      <span className="ticket-status"><i /> CONFIRMED</span>
                      <span className="ticket-number">#{ticket.booking_id.slice(0, 8)}</span>
                    </div>
                    <h3>{ticket.event_title}</h3>
                    <div className="ticket-details">
                      <span><small>ISSUED</small>{formatTime(ticket.created_at)}</span>
                      <span><small>SEAT</small>{ticket.seat_number}</span>
                    </div>
                    <p className="ticket-holder">{user?.full_name || user?.email || 'Ticket holder'}</p>
                  </div>
                  <div className="ticket-qr">
                    <img src={`data:image/png;base64,${ticket.qr_code}`} alt={`QR code for ${ticket.event_title}, seat ${ticket.seat_number}`} />
                    <span>SCAN AT ENTRY</span>
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>

        <aside className="activity-panel">
          <div className="activity-heading">
            <span className="activity-live"><i /> LIVE</span>
            <h3>Happening now</h3>
            <p>Fresh from the crowd, wherever you are.</p>
          </div>
          {activity.length === 0 ? (
            <div className="activity-empty">
              <span className="activity-pulse" />
              <p>Sales activity will show up here as tickets are issued.</p>
              <small>Listening for live updates</small>
            </div>
          ) : (
            <div className="activity-list" aria-live="polite">
              {activity.map((item) => (
                <div className="activity-item" key={item.id}>
                  <span className="activity-star">✦</span>
                  <div>
                    <strong>Ticket just issued</strong>
                    <p>{item.title}{item.seat ? ` · Seat ${item.seat}` : ''}</p>
                    <small>{formatTime(item.receivedAt)}</small>
                  </div>
                </div>
              ))}
            </div>
          )}
          <div className="activity-footnote"><span /> Shared live across Encore</div>
        </aside>
      </div>
    </div>
  )
}
