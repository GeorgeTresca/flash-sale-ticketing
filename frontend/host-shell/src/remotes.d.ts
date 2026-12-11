declare module 'mfe_events/EventCatalog' {
  import type { ComponentType } from 'react'

  const EventCatalog: ComponentType<{
    token: string
    user: { id?: string; email?: string; full_name?: string } | null
    socket: import('socket.io-client').Socket
  }>

  export default EventCatalog
}

declare module 'mfe_tickets/MyTickets' {
  import type { ComponentType } from 'react'

  const MyTickets: ComponentType<{
    token: string
    user: { id?: string; email?: string; full_name?: string } | null
    socket: import('socket.io-client').Socket
  }>

  export default MyTickets
}
