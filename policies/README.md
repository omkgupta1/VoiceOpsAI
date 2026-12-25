# VoiceOps Air policies

**VoiceOps Air is fictional.** These policies were written for this project. They
are not the policies of IndiGo, Air India or any real airline, even though the
demo places bookings on real flights.

They are the only source the agent may use for policy questions. One file per
topic, one `##` section per rule. Each section starts with an ID (`CAN-2`), which
is what an answer cites, so:

- keep IDs stable; retire one rather than reuse it for a different rule
- keep a section to one rule that makes sense on its own, because it is
  retrieved on its own
- write it the way it should be said out loud

## They must match the code

Where the system enforces a rule, the policy states what the code does. The
cancellation cutoff, the 48-hour window and the rescheduling limits are checked
by `services/flight-mock/tests/test_policies.py`.

The 48-hour free cancellation follows the DGCA's refund rules (CAR Section 3,
Series M, Part II, Rev. 3, effective 26 March 2026).

## Known gap

The same DGCA rules, in para 3(d), say statutory taxes and airport fees are
refunded even on a non-refundable fare. The system stores one fare amount with no
tax breakdown, so it can't do that. The policies leave it out on purpose: the
agent should say it can't confirm, not describe a refund that won't happen.
