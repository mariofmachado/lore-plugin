# Context profile (template)

Copy this file to `$LORE_HOME/context-profile.md` and fill it in. Every `/lore:` skill
loads it at bootstrap: it is the business lens every ingest judgment, scope proposal and
check verdict runs through. Keep it short. Data and references only, no skill logic.

The examples are from mobile game monetization, the domain lore was built for. Replace
them with yours.

## Who the research serves

- **Primary audience:** <who reads what you publish>
  _Example: live mobile game studios, post-soft-launch, running or building a
  direct-to-consumer web store._
- **Secondary audience:** <optional>
  _Example: payment platforms that serve those studios._

A source's relevance is judged against these audiences. A finding from an adjacent
field matters only insofar as it transfers.

## House rules (Gate F applies these before anything ships)

- **IP boundary:** <what may be published vs. what stays internal>
  _Example: frameworks and diagnoses are public; scoring weights, formulas and
  prioritization logic are not._
- **Punctuation / style bans:** <e.g. no em dashes in outward-facing text>
- **Voice pass:** <optional: the skill or checklist to run after check passes>

## Standing pre-vetted sources

Known-good and pre-classified. When one appears, apply this tier instead of
re-deriving it (still run the capture and claim-map gates per source).

| Source | Tier | Domain | Note |
|---|---|---|---|
| Baymard Institute | T1 | ecommerce | Checkout/UX usability research, large-sample |
| Nielsen Norman Group | T1 | ecommerce | UX research, controlled studies |
| <your source> | T1/T2/T3 | <domain> | <why> |

## Confidential client slugs

List them in `$LORE_HOME/config.json`, not here:

```json
{ "client_scopes": ["acme-client"] }
```

A source tagged with one of these never surfaces in a default `/lore:check`. Only a
context that names the slug can see it.

## Domains

`sources.domain` drives synthesis output. Add a domain by using a new value; no schema
change. _Example: `ecommerce`, `legal`._

## Recurring analytical dimensions

The axes your findings are usually sliced on. Only geography (`geography`) and data
vintage (`date_of_data`) are db columns; the rest are per-figure, so they live in the
passage snippet and parity copy and are found with full-text search.

_Example (game monetization):_
- **Genre:** Match-3, 4X Strategy, RPG, Casino, Gacha. One source spans many.
- **Geography:** markets behave differently (SEA, LATAM, MENA).
- **Lifecycle stage:** D1/D7/D30/D90.
- **Platform:** iOS vs Android.
- **Denominator:** MAU vs DAU vs installs vs payers. The highest-risk field; always
  weld it into the snippet.
- **Data vintage:** when collected, not published. Flag old data.
