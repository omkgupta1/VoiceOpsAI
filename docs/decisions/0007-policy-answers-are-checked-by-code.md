# 0007 — Policy answers are checked by code, then said word for word

**Status:** Accepted

## Context

Customers ask about rules as well as bookings: baggage, fees, refunds, pets. A
language model will answer those from general knowledge, fluently and wrongly.
Retrieval alone doesn't stop that: a model given the right passage can still
misread it, add to it, or not bother to search.

## Decision

`search_policy` (services/mcp-tools/app/policy.py) embeds the question with Azure
OpenAI, finds the 5 closest sections in Azure AI Search, and has `gpt-4.1-mini`
answer from those alone, with quotes. Then code decides whether it may be used:

1. every cited section was retrieved,
2. every quoted sentence is in it, word for word,
3. every number in the answer is in a cited section or the question.

Anything else becomes "I can't confirm that. Shall I put you through to a person?"

The AI service (services/ai/app/orchestrator/policy.py) keeps that intact:

- The checked text is said as it is. The conversation model never rephrases it;
  in a turn that also did something else, it writes only the other part.
- A reply that states a rule without a search is dropped and the search is run.
- If Azure is down, the agent says it can't check. Nobody guesses.

## Measured (`make eval-policy RUNS=3`, 60 questions)

| | |
|---|---|
| Answered correctly, right section cited | 138/138 |
| Refused, when no policy covers it | 42/42 |
| Median time | 1.7s |

These questions were also used to fix problems, so expect real customers to do
somewhat worse.

**Vector search, not hybrid.** Hybrid is the usual advice. Over the first 30
questions the right section came first 30 times with vector search, 28 with
hybrid plus the semantic ranker, 24 with hybrid and 22 with keywords. The sections
are short and customers don't use their words ("cat", not "pets"), so keyword
matches mostly add noise. `make eval-policy MODE=compare` repeats the comparison.

## What this does not guarantee

- A real quote next to a sentence it doesn't support passes the checks. It
  happened once: "depending on your fare" for a rule that applies to every fare.
  The policy was reworded and the eval now looks for it.
- The no-search check matches a list of subjects. A rule on a subject that isn't
  listed could slip past it.
- An answer is only as right as the policy. `test_policies.py` ties the numbers
  the code enforces to the text; the rest is prose someone has to keep true.

## Consequences

Two Azure regions, because the student subscription has chat-model quota only in
UAE North and that region takes no new search services. AI Search is on the free
tier; answers cost about $0.001 each. Azure may delete a free search service that
sits idle: `make policy-index` rebuilds the index in seconds.
