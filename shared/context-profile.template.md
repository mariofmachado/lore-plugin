# Context profile (template)

Copy this file to `$LORE_HOME/context-profile.md` and fill it in. Every `/lore:` skill
loads it at bootstrap: it is the business lens every ingest judgment, scope proposal and
check verdict runs through. Keep it short. Data and references only, no skill logic.

The examples come from several fields to show the shape. Replace them with yours.

## Who the research serves

- **Primary audience:** <who reads what you publish>
  _Example: county health officials planning vaccination outreach._
- **Secondary audience:** <optional>
  _Example: the nonprofits that run the clinics._

A source's relevance is judged against these audiences. A finding from an adjacent
field matters only insofar as it transfers.

## House rules (Gate F applies these before anything ships)

- **IP boundary:** <what may be published vs. what stays internal>
  _Example: findings are public; unpublished data and participant details are not._
- **House style (optional):** <spelling, tone or formatting rules for what you publish>
- **Voice pass:** <optional: the skill or checklist to run after check passes>

## Standing pre-vetted sources

Known-good and pre-classified. When one appears, apply this tier instead of
re-deriving it (still run the capture and claim-map gates per source).

| Source | Tier | Domain | Note |
|---|---|---|---|
| Cochrane Reviews | T1 | public-health | Systematic reviews, disclosed methods |
| OECD Data | T1 | economics | Official statistics, documented methodology |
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
change. _Example: `public-health`, `economics`, `legal`, `history`._

## Recurring analytical dimensions

The axes your findings are usually sliced on. Only geography (`geography`) and data
vintage (`date_of_data`) are db columns; the rest are per-figure, so they live in the
passage snippet and parity copy and are found with full-text search.

_Example (public health):_
- **Population:** age group, risk group, setting. One source spans many.
- **Geography:** country, region, urban vs rural.
- **Study design:** randomized trial, cohort, survey, case series.
- **Follow-up period:** 30 days, 1 year, 5 years.
- **Denominator:** enrolled vs treated vs completed. The highest-risk field; always
  weld it into the snippet.
- **Data vintage:** when collected, not published. Flag old data.
