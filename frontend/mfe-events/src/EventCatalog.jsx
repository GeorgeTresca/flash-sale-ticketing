import { useCallback, useEffect, useState } from 'react'
import './App.css'

const API_BASE = 'http://localhost:8080'

async function request(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, options)
  const upstream = response.headers.get('x-upstream-server')
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    throw new Error(body?.detail || body?.message || `Request failed (${response.status})`)
  }
  return { body, upstream }
}

function formatDate(value) {
  if (!value) return 'Date to be announced'
  return new Date(value).toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  })
}

export default function EventCatalog({ token = '', user = null, socket = null }) {
  const [events, setEvents] = useState([])
  const [selectedEventId, setSelectedEventId] = useState('')
  const [seats, setSeats] = useState([])
  const [selectedSeat, setSelectedSeat] = useState(null)
  const [booking, setBooking] = useState(null)
  const [loadingEvents, setLoadingEvents] = useState(true)
  const [loadingSeats, setLoadingSeats] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [upstream, setUpstream] = useState('')

  const selectedEvent = events.find((event) => event.id === selectedEventId)

  useEffect(() => {
    let active = true
    request('/api/catalog/events')
      .then(({ body }) => {
        if (!active) return
        setEvents(body)
        setSelectedEventId(body[0]?.id || '')
      })
      .catch((requestError) => {
        if (active) setError(requestError.message)
      })
      .finally(() => {
        if (active) setLoadingEvents(false)
      })
    return () => { active = false }
  }, [])

  const refreshSeats = useCallback(async (eventId = selectedEventId) => {
    if (!eventId) return
    try {
      const { body } = await request(`/api/catalog/events/${eventId}/seats`)
      setSeats(body.seats)
      setError('')
    } catch (requestError) {
      setError(requestError.message)
    } finally {
      setLoadingSeats(false)
    }
  }, [selectedEventId])

  useEffect(() => {
    if (!selectedEventId) return undefined

    let active = true
    request(`/api/catalog/events/${selectedEventId}/seats`)
      .then(({ body }) => {
        if (!active) return
        setSeats(body.seats)
        setError('')
      })
      .catch((requestError) => {
        if (active) setError(requestError.message)
      })
      .finally(() => {
        if (active) setLoadingSeats(false)
      })

    return () => { active = false }
  }, [selectedEventId])

  useEffect(() => {
    if (!socket) return undefined

    const onSeatUpdate = (event) => {
      if (event.event_id !== selectedEventId) return
      setSeats((current) => current.map((seat) =>
        seat.id === event.seat_id
          ? { ...seat, status: event.status }
          : seat,
      ))
      if (event.status === 'SOLD') setSelectedSeat(null)
    }
    const onInventoryUpdate = (inventory) => {
      if (inventory.event_id !== selectedEventId) return
      setEvents((current) => current.map((item) =>
        item.id === inventory.event_id
          ? { ...item, available_seats: inventory.available_seats }
          : item,
      ))
    }
    const onTicketIssued = (event) => {
      if (booking && event.event_id === booking.event_id && event.seat_id === booking.seat_id) {
        setNotice(`Your ticket for ${event.event_title || selectedEvent?.name || 'this event'} is confirmed.`)
        refreshSeats()
      }
    }

    socket.on('seat_update', onSeatUpdate)
    socket.on('inventory_update', onInventoryUpdate)
    socket.on('ticket_issued', onTicketIssued)
    return () => {
      socket.off('seat_update', onSeatUpdate)
      socket.off('inventory_update', onInventoryUpdate)
      socket.off('ticket_issued', onTicketIssued)
    }
  }, [socket, selectedEventId, booking, selectedEvent, refreshSeats])

  function chooseEvent(eventId) {
    setSelectedEventId(eventId)
    setLoadingSeats(true)
    setSelectedSeat(null)
    setBooking(null)
    setNotice('')
    setError('')
  }

  async function reserveSeat() {
    if (!token || !selectedSeat) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const result = await request('/api/bookings/reserve', {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${token}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ seat_id: selectedSeat.id }),
      })
      setBooking(result.body)
      setUpstream(result.upstream || 'not reported')
      setNotice(`Seat ${result.body.seat_number} is reserved for you.`)
      await refreshSeats()
    } catch (requestError) {
      setError(requestError.message)
      await refreshSeats()
    } finally {
      setBusy(false)
    }
  }

  async function checkout() {
    if (!token || !booking) return
    setBusy(true)
    setError('')
    try {
      const result = await request('/api/bookings/checkout', {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${token}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ booking_id: booking.booking_id }),
      })
      setUpstream(result.upstream || upstream || 'not reported')
      setNotice('Payment is processing. Your confirmed ticket will appear in My tickets.')
    } catch (requestError) {
      setError(requestError.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="events-mfe">
      {error && <div className="events-alert error" role="alert">{error}</div>}
      {loadingEvents ? (
        <div className="events-empty">Finding the next great night…</div>
      ) : events.length === 0 ? (
        <div className="events-empty">No events are available right now.</div>
      ) : (
        <>
          <div className="event-cards">
            {events.map((event, index) => (
              <button
                className={`event-card ${selectedEventId === event.id ? 'selected' : ''}`}
                key={event.id}
                onClick={() => chooseEvent(event.id)}
              >
                <span className={`event-card-art art-${index % 3}`}>
                  <span>{index === 0 ? '✳' : index === 1 ? '♫' : '✦'}</span>
                  <small>{index === 0 ? 'LIVE MUSIC' : index === 1 ? 'IDEAS & PEOPLE' : 'ON STAGE'}</small>
                </span>
                <span className="event-card-body">
                  <span className="event-date">{formatDate(event.starts_at)}</span>
                  <strong>{event.name}</strong>
                  <span className="event-location">{event.venue}</span>
                  <span className="event-card-bottom">
                    <span>{event.available_seats} seats left</span>
                    <span>${Number(event.price || 0).toFixed(0)} <small>/ ticket</small></span>
                  </span>
                </span>
              </button>
            ))}
          </div>

          {selectedEvent && (
            <section className="seat-panel" aria-label={`${selectedEvent.name} seat selection`}>
              <div className="seat-panel-heading">
                <div>
                  <span className="events-overline">CHOOSE YOUR SEAT</span>
                  <h3>{selectedEvent.name}</h3>
                  <p>{selectedEvent.venue} <span>·</span> {formatDate(selectedEvent.starts_at)}</p>
                </div>
                <div className="seat-legend">
                  <span><i className="legend-available" /> Available</span>
                  <span><i className="legend-locked" /> Locked</span>
                  <span><i className="legend-sold" /> Sold</span>
                </div>
              </div>

              <div className="stage-label"><span /> STAGE <span /></div>
              {loadingSeats ? (
                <div className="events-empty">Updating seat map…</div>
              ) : (
                <div className="seat-grid">
                  {seats.map((seat) => (
                    <button
                      type="button"
                      key={seat.id}
                      className={`seat seat-${seat.status.toLowerCase()} ${selectedSeat?.id === seat.id ? 'seat-selected' : ''}`}
                      disabled={seat.status !== 'AVAILABLE' || Boolean(booking)}
                      title={`${seat.seat_number} — ${seat.status}`}
                      aria-label={`${seat.seat_number}, ${seat.status}`}
                      onClick={() => { setSelectedSeat(seat); setNotice(''); setError('') }}
                    >
                      {seat.seat_number}
                    </button>
                  ))}
                </div>
              )}
              {notice && <div className="events-alert success" role="status">{notice}</div>}
              <div className="seat-actions">
                <div className="seat-selection-copy">
                  {booking
                    ? <><strong>Seat {booking.seat_number} reserved</strong><span>Complete checkout to secure your ticket.</span></>
                    : selectedSeat
                      ? <><strong>Seat {selectedSeat.seat_number}</strong><span>${Number(selectedEvent.price || 0).toFixed(0)} · {user ? 'Ready to reserve' : 'Sign in to reserve'}</span></>
                      : <span>Select an available seat to get started.</span>}
                </div>
                {booking ? (
                  <button className="events-action" disabled={busy} onClick={checkout}>
                    {busy ? 'Processing…' : 'Checkout'} <span>↗</span>
                  </button>
                ) : (
                  <button className="events-action" disabled={!selectedSeat || !token || busy} onClick={reserveSeat}>
                    {busy ? 'Reserving…' : 'Reserve seat'} <span>↗</span>
                  </button>
                )}
              </div>
              {!user && selectedSeat && <p className="events-signin-note">Sign in above to reserve this seat.</p>}
              {upstream && <p className="upstream-label">Booking handled by <code>{upstream}</code></p>}
            </section>
          )}
        </>
      )}
    </div>
  )
}
