declare module 'mfe_events/EventCatalog' {
  import type { ComponentType } from 'react'

  const EventCatalog: ComponentType<{
    token: string
    user: { id?: string; email?: string; full_name?: string } | null
    socket?: import('socket.io-client').Socket | null
  }>

  export default EventCatalog
}
