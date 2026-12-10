import type { Trip } from '@/lib/api';

/** Upcoming, past or cancelled: how a traveller thinks about their trips. */
export type TripGroup = 'upcoming' | 'past' | 'cancelled';

export function tripGroup(trip: Trip, now = Date.now()): TripGroup {
  if (trip.status === 'CANCELLED') return 'cancelled';
  const ahead = new Date(trip.scheduled_departure).getTime() > now;
  return ahead && (trip.status === 'CONFIRMED' || trip.status === 'RESCHEDULED') ? 'upcoming' : 'past';
}

export function byDeparture(a: Trip, b: Trip): number {
  return new Date(a.scheduled_departure).getTime() - new Date(b.scheduled_departure).getTime();
}
