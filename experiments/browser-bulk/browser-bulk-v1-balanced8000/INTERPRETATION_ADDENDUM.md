# Interpretation addendum — before final scoring

This clarifies terminology from the frozen protocol. It changes no estimator, preprocessing, calibration, feature value, split or source hash. The candidate remains frozen; fresh final scoring is pending.

## Availability marker

The provider schema defines `created_at` as a database timestamp with a `now()` default. This supports using it as a record/ingestion marker; it does **not** establish an exact public API visibility time or a verified upper bound on later publication/cache latency. [Pinned provider schema](https://github.com/deadlock-api/deadlock-api/blob/98d457689b238a477956f20979924074024a2c74/db/clickhouse/default/match_player.sql).

The frozen code purges by the maximum timestamp across the latest twelve player records and rejects metadata timestamps before the possible match end. Every retained main/outer/inner training outcome passes that recorded-marker test. Its phrase “conservative availability upper bound” must be read as an operational assumption, **not proven public accessibility**. Actual historical public visibility and an additional publication-delay bound are unknown. This is retrospective offline evidence, not proof that the pipeline could have been deployed at those historical instants.

`availability-marker-review.json` records boundary margins and counts within hypothetical60/300/900/3600/86400second delays. These quantify sensitivity; they are not measured service delays and were not used to retune or refit the candidate.

## Raw metadata item events

The same provider schema derives an `abilities` list from `items.item_id`, and separately filters `upgrades.*` by a shop-item dictionary, positive event time and an upgrade-info bit. Therefore the unfiltered `items.*` arrays are not established as shop-only transactions. [Pinned provider schema](https://github.com/deadlock-api/deadlock-api/blob/98d457689b238a477956f20979924074024a2c74/db/clickhouse/default/match_player.sql).

Frozen columns named `purchases_last180_*` count positive raw metadata item acquisition/event timestamps. They were not filtered by the shop dictionary or validated component/upgrade flags. Interpret the `transactions` arm as **unclassified item/ability event activity**, not verified shop purchases, owned inventory slots or item power-spike value. The saved column/model names remain unchanged for exact provenance; presentation labels use “raw item events.” No item-ownership or item-effectiveness conclusion is supported by this arm.

Completeness and historical as-of availability of raw records, including consumed/replaced upgrades, remain unverified; this is an exploratory metadata-feature arm.

The primary additive comparison excludes that arm, so this clarification does not alter its probabilities. The existing live-v2 controller ownership proof concerns a different source and cannot validate these bulk-event semantics automatically. Any future verified inventory experiment needs a new feature specification/candidate and appropriately fresh testing.
