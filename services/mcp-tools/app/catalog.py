"""
What the model reads about each tool: its description and its arguments.

Extracted verbatim (by syntax tree, not retyped) from the AI service's
`app/tools/flight.py` when the tools moved behind MCP. These strings are prompt
engineering as much as documentation — the eval was measured against exactly
this text — so change them only with `make eval` before and after.

`mutating` records which tools change state. It is advertised to clients as MCP
annotations, but the AI service does NOT trust it: it keeps its own list, and
treats any tool it does not recognise as mutating (fail closed).
"""

from __future__ import annotations

from typing import Any

CATALOG: dict[str, dict[str, Any]] = {'check_flight_status': {'name': 'check_flight_status',
                         'description': 'Get the current status of a flight by its '
                                        'flight number, including delays, gate and '
                                        'terminal. Use when the customer asks whether '
                                        'a flight is on time, delayed or cancelled. '
                                        'Requires only a flight number, not a booking.',
                         'arguments': {'flight_number': 'The flight number, e.g. AI302 '
                                                        'or 6E455'},
                         'required': ['flight_number'],
                         'mutating': False},
 'get_booking': {'name': 'get_booking',
                 'description': 'Look up a booking by its six-character reference '
                                '(PNR). Call this first for ANY request about an '
                                'existing booking - cancelling, rescheduling, refunds, '
                                'or checking details - so you can confirm the details '
                                'back to the customer before acting.',
                 'arguments': {'pnr': 'The six-character booking reference, e.g. '
                                      '7MGFXC'},
                 'required': ['pnr'],
                 'mutating': False},
 'cancel_booking': {'name': 'cancel_booking',
                    'description': 'Cancel a booking and start a refund if the fare is '
                                   'refundable. This cannot be undone. Only call it '
                                   'after the customer has explicitly confirmed they '
                                   'want to cancel that specific booking.',
                    'arguments': {'pnr': 'The six-character booking reference, e.g. '
                                         '7MGFXC'},
                    'required': ['pnr'],
                    'mutating': True},
 'get_reschedule_options': {'name': 'get_reschedule_options',
                            'description': 'List alternative flights a booking can be '
                                           'moved to, on the same route. Call this '
                                           'before rescheduling so the customer can '
                                           'choose, and read the options back to them.',
                            'arguments': {'pnr': 'The six-character booking reference, '
                                                 'e.g. 7MGFXC'},
                            'required': ['pnr'],
                            'mutating': False},
 'reschedule_booking': {'name': 'reschedule_booking',
                        'description': 'Move a booking to a different flight on the '
                                       'same route. Only call after the customer has '
                                       'chosen one of the options from '
                                       'get_reschedule_options and confirmed it.',
                        'arguments': {'pnr': 'The six-character booking reference, '
                                             'e.g. 7MGFXC',
                                      'flight_number': 'The flight number the customer '
                                                       'chose, e.g. SG584'},
                        'required': ['pnr', 'flight_number'],
                        'mutating': True},
 'check_refund_status': {'name': 'check_refund_status',
                         'description': 'Get the status of any refunds for a booking. '
                                        'Use when the customer asks where their money '
                                        'is or whether a refund has been processed.',
                         'arguments': {'pnr': 'The six-character booking reference, '
                                              'e.g. 7MGFXC'},
                         'required': ['pnr'],
                         'mutating': False},
 'escalate_to_human': {'name': 'escalate_to_human',
                       'description': 'Transfer the call to a human agent. Call this '
                                      'whenever the customer asks for a person, a '
                                      'human, a real agent, a manager, or to be put '
                                      'through to someone. Also call it when you '
                                      'cannot complete their request, or when you are '
                                      'unsure and acting anyway could be harmful. You '
                                      'must call this tool to actually transfer the '
                                      'call - saying you will transfer them does '
                                      'nothing on its own.',
                       'arguments': {'reason': 'A short explanation of why a human is '
                                               'needed'},
                       'required': ['reason'],
                       'mutating': False},
 'check_airport_weather': {'name': 'check_airport_weather',
                           'description': 'Get the current weather at an airport, '
                                          'using its three-letter code like DEL or '
                                          'BOM. Call this when the customer asks about '
                                          'weather, or whether weather might delay or '
                                          'has delayed a flight. Returns temperature, '
                                          'wind, visibility and whether conditions are '
                                          'likely to cause delays.',
                           'arguments': {'airport_code': 'The three-letter airport '
                                                         'code, e.g. DEL for Delhi'},
                           'required': ['airport_code'],
                           'mutating': False},
 'check_aircraft_position': {'name': 'check_aircraft_position',
                             'description': 'Find out where an aircraft is right now — '
                                            'whether it is in the air, its altitude '
                                            'and speed. Call this when the customer '
                                            'asks where their plane is, whether it has '
                                            'taken off, or whether it is still flying. '
                                            'This is live position data, not the '
                                            'schedule; use check_flight_status for '
                                            'delays.',
                             'arguments': {'flight_number': 'The flight number, e.g. '
                                                            'AI302 or 6E455'},
                             'required': ['flight_number'],
                             'mutating': False},
 'search_policy': {'name': 'search_policy',
                   'description': 'Answer a general question about the airline\'s rules: '
                                  'baggage allowance, fees, refund and cancellation '
                                  'rules, check-in times, ID, delays and compensation, '
                                  'children, pets, special assistance, name corrections. '
                                  'Always use this for such questions, never your own '
                                  'knowledge. Not for looking up or changing a '
                                  'particular booking or flight.',
                   'arguments': {'question': 'The customer\'s question as one complete '
                                             'sentence, using only details they said '
                                             'in this conversation. Do not add their '
                                             'membership tier, fare or airline unless '
                                             'they asked about it.'},
                   'required': ['question'],
                   'mutating': False}}
