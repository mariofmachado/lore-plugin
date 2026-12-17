# Source tiers

How much weight a source can carry. Loaded by every `/lore:` skill at bootstrap.

Tier is a db column (`sources.source_tier`), not a folder. Assign it at ingest.

| Tier | What qualifies | Examples |
|---|---|---|
| **T1** | Peer-reviewed, controlled experiments, large-sample primary research with disclosed methodology | Baymard Institute, Nielsen Norman Group (NN/g), RevenueCat controlled experiments, Stripe holdback/controlled tests |
| **T2** | Commissioned research, platform self-disclosures, vendor reports with partial methodology | Platform state-of reports, commissioned surveys, vendor benchmark reports with disclosed n |
| **T3** | Case studies, secondary reporting, practitioner posts, news coverage of primary data | Single-company case studies, blog write-ups of others' data, trade-press summaries |

Tier governs how a claim may be used: T1 can anchor a benchmark; T3 is supporting
color and must never be the sole basis for a headline figure. Source-type
(`sources.source_type`) is orthogonal and also recorded: peer-reviewed,
commissioned, platform-disclosure, case-study, practitioner, secondary.

Standing pre-vetted sources (known-good, pre-classified) live in the operator's
`$LORE_HOME/context-profile.md`, not here.
