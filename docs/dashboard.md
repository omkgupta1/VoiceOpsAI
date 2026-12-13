# Web portals

Next.js 15 + React 19 + Tailwind v4, `services/web/`. `make web`, then
http://localhost:3001. Animation is `motion` (`motion/react`), icons are
`lucide-react`.

The public landing page is `/`. Sign in at `/login` (one click on any demo
account; all use password `voiceops123`, created by `make demo`) and you land in
your role's portal:

| Role | Portal | Home |
|---|---|---|
| `USER` (12 travellers, 2 to 20 trips each) | **My Trips** | `/my` |
| `SUPERVISOR` (`supervisor@`, `agent1@`, `agent2@voiceops.ai`) | **Support Desk** | `/desk` |
| `ADMIN` (`admin@voiceops.ai`) | **Control Tower** | `/admin` |

Each portal has its own navigation, so nobody sees a link they can't use. Opening
another portal's URL sends you back to your own (`useSession` in
`components/shell.tsx`). That is a convenience: the API checks every request
against the token's role, so a customer who reached `/admin` would still get 403
from every endpoint it calls.

## Screens

**My Trips (customers):** read-only by design. Every change goes through the
voice agent, which reads it back and waits for a yes.

| Screen | Shows |
|---|---|
| Home | Next flight with a live countdown, trip and refund stats, the next boarding passes, refund tracker, requests passed to staff |
| My trips | Upcoming / past / cancelled boarding passes, search, a detail drawer (gate, seat, fare type, delay, refund progress) |
| Refunds | Every refund with a three-step tracker (requested → under review → refunded or rejected) and the admin's note |
| Talk to us | Voice call in the browser, call my phone, or chat |
| Past conversations | Every call with its transcript (plain language, no tool internals), and staff resolutions |
| Profile | Name, phone (how the agent recognises you), seat / meal / language, notifications, theme, password, membership card |

**Support Desk (supervisors):**

| Screen | Shows |
|---|---|
| Queue | Escalation tickets by priority; Active / Mine / Unclaimed / Resolved; claim in one click |
| Ticket | The full transcript with tool calls, the customer and their bookings; claim, release, resolve with a note the customer sees |
| Customers | Search by name, email, phone or PNR; a customer's bookings, calls and tickets |
| Call log | Every call, filterable by status; one call's transcript, details and jobs; escalate |
| Support console | The same agent, with every tool call, argument and timing shown |

**Control Tower (admins):** everything a supervisor has, plus:

| Screen | Shows |
|---|---|
| Overview | KPIs, how calls ended, calls by intent, live audit feed, refunds waiting |
| Refunds | Approve or reject every refund (a rejection needs a reason) |
| Customers & bookings | As the desk, plus **Cancel** on any upcoming booking (same rules as the agent) |
| Audit log | Every recorded action, filter by action, source (portal or voice agent) and text; details per entry |
| Traces | Jaeger traces through the API, summarised; a waterfall per trace |
| Job queue | Live depth, dead letters with requeue, attempt history with backoff |
| Failures | Retry rate, backoff, failures by service |
| Users & roles | Switch staff between supervisor and admin, switch accounts off |

## Support panel

`components/support.tsx`, used by all three portals.

- **Voice call:** WebRTC to Pipecat (`lib/realtime.ts`). A big animated orb shows
  whose turn it is; it scales with your microphone level while you talk.
- **Call my phone:** the agent rings you through Twilio. The transcript follows
  in the panel by polling the saved turns. Shown as "coming soon" in production:
  a Twilio trial account can't stream call audio.
- **Chat:** typed turns through `/api/voice/turn`.

**Starting from a flight.** "Talk to the agent about this flight" in a trip's
drawer opens `/my/support?pnr=…`. A banner shows the flight. In chat, the
agent's question ("…Is your question about this flight?") appears at once with
**Yes, this flight** / **No, something else**; on a voice or phone call it is
the first thing the agent says. After a yes, the customer never has to read out
the reference. "Not about this flight" drops the context. The opening line
comes from the server (`services/ai/app/core/focus.py`), not the model, and is
saved as the agent's first turn.

Hold-to-talk was removed from the UI. Its endpoint (`/api/voice/turn/audio`)
still exists for the eval and tests.

Customers see what the agent did in plain words ("Looked up your booking").
Staff see the raw tool calls, arguments, error codes and per-stage timings.

## Design system

`app/globals.css` holds every token. Components read tokens and never name a
literal colour, so light and dark are one set of overrides on
`[data-theme="dark"]`. The theme (light, dark or system) is applied by a
script in `<head>` before first paint, so there is no flash; it is stored in
`localStorage` and can also be set from the profile page.

| Token | Used for |
|---|---|
| `--grad` (pink → rose → coral) | primary buttons, the logo, boarding-pass stubs, active tabs |
| `--color-accent` (pink) | links, focus rings, active nav |
| `--color-accent2` (coral) | secondary emphasis |
| `--color-ok / warn / bad / info` | status only (never a chart series) |

Status colours come from one map (`STATUS` in `components/ui.tsx`) and resolve
to **inline styles** built from `rgb(var(--x-rgb) / alpha)`. Tailwind can't see a
class name assembled at runtime, so `text-[var(--color-${tone})]` would compile
to nothing. Arbitrary values must spell out `var()`: Tailwind v4 dropped the
`text-[--x]` shorthand.

### Motion

- Page transitions in the shell; staggered card entry; spring-animated tab and
  nav indicators (`layoutId`); modals and drawers spring in.
- Every button lifts on hover and presses on click; primary buttons have a light
  sweep (`.shine`).
- Numbers count up when they scroll into view (`CountUp`).
- The landing page flies a plane along an SVG arc (`<animateMotion>`), with
  drifting clouds and floating product cards; sections reveal on scroll.
- Everything respects `prefers-reduced-motion`.

### Charts

No chart library. A single series is one hue with its value written beside
the bar. States use the reserved status colours and always have a text label,
so colour is never the only signal. Every bar has a hover title.

## Token storage

The JWT is kept in `localStorage`. That is the pragmatic choice behind a login,
and the cost is worth stating plainly: any script running on this origin can
read it, so an XSS becomes a stolen session. A production deployment should move
to an `httpOnly` cookie set by a server route.
