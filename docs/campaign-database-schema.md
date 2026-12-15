# Campaign database schema

This document defines the reviewed SQLite persistence model for campaign
metadata, configuration, publication history, and daily analytics. The
executable schema is maintained by the versioned migrations in
`migrations/versions/`; campaigns are managed by versions
`001` through `004`.

## Design rules

- Campaign IDs are stable, human-readable slugs (`TEXT PRIMARY KEY`) and are
  never reused. New IDs are generated from the campaign name with a numeric
  suffix when needed.
- Campaign configuration is stored in normalized tables rather than JSON so
  task-type ordering, publication history, and analytics remain queryable and
  enforceable.
- SQLite timestamps are stored as UTC ISO-8601 `TEXT` with seconds precision
  (`YYYY-MM-DDTHH:MM:SS+00:00`). Calendar dates use `YYYY-MM-DD`; campaign end
  dates are inclusive in UTC.
- Creator, updater, and publication actors are Wikimedia usernames stored as
  `TEXT`. Scout does not keep a local user table, so these columns are not
  foreign keys to a users table.
- Existing and seeded campaigns must remain readable without rewriting rows.
  Provenance that was never recorded stays `NULL` rather than being fabricated.

## Entity relationship diagram

```mermaid
erDiagram
    campaigns ||--o{ campaign_task_types : "ordered task types"
    campaigns ||--o{ campaign_publication_history : "visibility audit"
    campaigns ||--o{ campaign_analytics_daily : "daily aggregates"
```

The `task_type`, `country`, and `geographic_scope` values reference
application catalogs rather than database tables:

- `task_type` is validated against `services/property_catalog.py`, including
  the rule that it applies to the campaign's `topic`.
- `country` and `geographic_scope` are validated through the country/region
  resolver; `geographic_scope` is the display label shown to editors.
- Publication and edit actors come from the Wikimedia OAuth session.

## Tables

### `campaigns`

One row per campaign definition and its current configuration.

| Column | Type | Null / default | Purpose |
| --- | --- | --- | --- |
| `id` | `TEXT` | Primary key | Stable slug identifier used in URLs and foreign keys. |
| `name` | `TEXT` | `NOT NULL` | Display name, at most 120 characters (application-validated). |
| `description` | `TEXT` | `NOT NULL` | Public description, at most 1000 characters. |
| `country` | `TEXT` | `NOT NULL` | Resolved country or region identifier, at most 100 characters. |
| `geographic_scope` | `TEXT` | `NOT NULL` | Human-readable geographic scope, at most 120 characters. |
| `topic` | `TEXT` | `NOT NULL` | Catalog topic key such as `musicians`. |
| `start_date` | `TEXT` | `NULL` | Optional UTC start calendar date (`YYYY-MM-DD`). |
| `end_date` | `TEXT` | `NULL` | Optional inclusive UTC end calendar date. |
| `image_url` | `TEXT` | `NULL` | Optional direct HTTPS image on `upload.wikimedia.org`; max 2048 characters. |
| `position` | `INTEGER` | `NOT NULL` | Campaign display order, assigned as `MAX(position) + 1` on create. |
| `is_published` | `INTEGER` | `NOT NULL DEFAULT 1` | Visibility source of truth (`0` hidden, `1` public). New drafts are inserted as `0`. Legacy rows default to published. |
| `created_at` | `TEXT` | `NULL` | UTC timestamp when a maintainer created the campaign. `NULL` for legacy/seed rows imported without provenance. |
| `created_by` | `TEXT` | `NULL` | Maintainer who created the campaign. Immutable after creation. |
| `updated_at` | `TEXT` | `NULL` | UTC timestamp of the last configuration edit. |
| `updated_by` | `TEXT` | `NULL` | Maintainer who made the last configuration edit. |
| `revision` | `INTEGER` | `NOT NULL DEFAULT 1` | Optimistic concurrency version; incremented on each saved edit. |

Explicit index:

- `idx_campaigns_publication_position (is_published, position)` supports the
  public published listing and management ordering.

Publication state is intentionally **derived** rather than stored in a second
column so it cannot drift out of sync. The campaign data layer calls
`services.campaign_lifecycle.derive_campaign_state()`. The complete rules,
actors, and transition matrix are in [Campaign lifecycle](campaign-lifecycle.md):

| Lifecycle state | Condition |
| --- | --- |
| `draft` | `is_published = 0` and the campaign has no publication-history rows. |
| `published` | `is_published = 1`. |
| `unpublished` | `is_published = 0` and at least one publication-history row exists. |
| `archived` (future) | Not implemented; a future archive marker would take precedence over the conditions above. |

Archive and delete operations are not part of the current lifecycle, so the
schema does not add unused archive/delete columns. Archive is specified as a
future, maintainer-only state in [Campaign lifecycle](campaign-lifecycle.md);
adding it requires a new migration, audit changes, routes, UI, and permission
updates. Delete remains out of scope.

### `campaign_task_types`

Ordered many-to-many assignment of catalog task types to a campaign.

| Column | Type | Null / default | Purpose |
| --- | --- | --- | --- |
| `campaign_id` | `TEXT` | `NOT NULL`, FK -> `campaigns.id` | Owning campaign. |
| `task_type` | `TEXT` | `NOT NULL` | Catalog task-type key selected for the campaign. |
| `position` | `INTEGER` | `NOT NULL` | Zero-based order within the campaign. |

Constraints and indexes:

- `PRIMARY KEY (campaign_id, task_type)` prevents duplicate assignments.
- `UNIQUE (campaign_id, position)` keeps each ordering slot unique.
- `ON DELETE CASCADE` removes assignments when a campaign row is deleted.
- `idx_campaign_task_types_task_type (task_type, campaign_id)` supports task
  matching and analytics joins by task type.

### `campaign_publication_history`

Append-only audit log of publish and unpublish actions.

| Column | Type | Null / default | Purpose |
| --- | --- | --- | --- |
| `id` | `INTEGER` | Primary key, autoincrement | Monotonic history identifier. |
| `campaign_id` | `TEXT` | `NOT NULL`, FK -> `campaigns.id` | Campaign whose visibility changed. |
| `action` | `TEXT` | `NOT NULL` | `published` or `unpublished` (`CHECK` constraint). |
| `actor_username` | `TEXT` | `NOT NULL` | Maintainer who performed the transition. |
| `changed_at` | `TEXT` | `NOT NULL` | UTC timestamp of the transition. |

Indexes and delete behavior:

- `idx_campaign_publication_history_campaign (campaign_id, id DESC)` serves the
  dashboard history and lifecycle-state existence check.
- The foreign key has no cascade. History rows guard campaign deletion and
  preserve the audit trail. Publication changes are recorded here in the same
  transaction as the `is_published` update, and duplicate state changes are
  ignored.

### `campaign_analytics_daily`

Daily aggregate counters with no per-editor event records.

| Column | Type | Null / default | Purpose |
| --- | --- | --- | --- |
| `campaign_id` | `TEXT` | `NOT NULL`, FK -> `campaigns.id` | Owning campaign. |
| `metric` | `TEXT` | `NOT NULL` | `campaign_view` or `task_open` (`CHECK` constraint). |
| `metric_date` | `TEXT` | `NOT NULL` | UTC calendar date (`YYYY-MM-DD`). |
| `event_count` | `INTEGER` | `NOT NULL DEFAULT 0` | Non-negative count (`CHECK (event_count >= 0)`). |

Constraints and indexes:

- `PRIMARY KEY (campaign_id, metric, metric_date)` makes daily increments
  upserts and supports per-campaign reports.
- `ON DELETE CASCADE` removes aggregates with a deleted campaign.
- `idx_campaign_analytics_retention (metric_date)` supports pruning rows older
  than the 90-day retention window.

### `schema_migrations`

Ledger maintained by `migrations/runner.py`: `version TEXT PRIMARY KEY`,
`description TEXT NOT NULL`, and `applied_at TEXT NOT NULL` in UTC ISO-8601
format. Each migration version is recorded exactly once in the same
transactional savepoint as its schema changes.

## Timestamp and audit conventions

- `created_at`/`created_by` are written once on campaign creation and are never
  changed by edits or publication changes.
- `updated_at`/`updated_by` describe the latest saved configuration edit.
  Publication transitions do not increment `revision`; their actor and time are
  captured in `campaign_publication_history`.
- `revision` starts at `1` and is checked and incremented in the same
  transaction as the update, so stale edit submissions are rejected.
- Seed campaigns may have `NULL` creator/updater timestamps because the JSON
  seed file has no author metadata. The first maintainer edit populates
  `updated_at`/`updated_by` without inventing a `created_by`.

## Constraints and validation ownership

SQLite enforces primary keys, foreign keys (with `PRAGMA foreign_keys = ON` on
every Scout connection), uniqueness, `NOT NULL`, and the publication/analytics
`CHECK` constraints. Configuration rules are enforced in
`services/campaigns.py` before persistence and revalidated on reads:

- required non-empty text fields and their maximum lengths;
- supported topics and topic-applicable task types;
- recognized countries/regions and validated HTTPS Wikimedia image URLs;
- strict `YYYY-MM-DD` dates with `start_date <= end_date`;
- optimistic concurrency through `revision`.

SQLite cannot add table-level `CHECK` constraints to existing tables without a
table rebuild, so the original `is_published` and `revision` invariants remain
application-validated for compatibility with historical databases.

## Existing campaign compatibility and migration path

1. `001_campaign_management_tables` creates the core tables or upgrades a
   legacy `campaigns` table in place, adding missing columns with defaults and
   preserving campaign and task-type rows.
2. `002_campaign_publication_history` adds the audit table and index.
3. `003_campaign_analytics_daily` adds daily aggregates and the retention
   index.
4. `004_campaign_audit_and_indexes` adds nullable `created_at`/`created_by`
   columns and the two query indexes without rewriting existing rows. Legacy
   and seeded campaigns retain `NULL` provenance values.

Migrations are discovered in filename order, recorded in `schema_migrations`,
and applied atomically. Rolling back `004` removes only the audit columns and
indexes while preserving campaign rows; rolling back `001`-`003` is destructive
because it drops campaign data, history, or analytics tables. See
[Database migrations](database-migrations.md) for backup and recovery
commands.

## Design review decisions

- Keep `is_published` plus append-only history as the lifecycle state source;
  derive draft/unpublished/published rather than storing a redundant status.
  The lifecycle specification additionally defines a future archived state and
  its transition rules.
- Keep usernames as `TEXT` without a local users table because authentication
  identities are owned by Wikimedia OAuth.
- Keep task types, countries, and scopes application-validated because their
  catalogs are code/cache driven, not fixed database tables.
- Add nullable creator fields for safe legacy adoption and populate them for
  all new maintainer-created campaigns.
- Index only query-backed access paths: published/position ordering,
  campaign-to-task-type joins, publication history lookup, and analytics
  retention pruning.
