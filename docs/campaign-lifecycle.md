# Campaign lifecycle

This document is the reviewed specification for campaign lifecycle states and
transitions. It is the authoritative description of what each state means, who
may move a campaign between states, and which rules are implemented today.

The executable copy of these rules lives in
`services/campaign_lifecycle.py`. Status labels in the maintainer dashboard and
the derived `status` value returned by the campaign data layer use that module,
so the documentation and application behavior share one source of truth.

## Current status

| Capability | Status |
| --- | --- |
| `draft`, `published`, `unpublished` states | Implemented |
| Publish, unpublish, and configuration edits | Implemented |
| `archived` state and archive/restore transitions | Specified, **not implemented** |
| Separate review state | Not needed; decision recorded below |
| Delete | Out of scope |

Archive has no database column, route, dashboard control, or permission today.
It is documented so a future implementation has agreed semantics; do not
describe archive as an available action.

## States

| State | Publicly visible | Derived when | Meaning |
| --- | --- | --- | --- |
| `draft` | No | `is_published = 0`, no publication-history rows, and not archived | A new or never-published campaign being prepared privately. |
| `published` | Yes | `is_published = 1` and not archived | The live campaign, shown in the public directory and used by campaign task surfaces. |
| `unpublished` | No | `is_published = 0`, at least one publication-history row, and not archived | A previously published campaign deliberately hidden while its configuration, task types, analytics, and history are retained. |
| `archived` (future) | No | `archived_at IS NOT NULL` (future column) | A retired, read-only campaign kept for audit and historical reference. Not present in current databases. |

Exactly one state applies to a campaign. `is_published` remains the single
source of truth for public visibility; the presence of publication history
distinguishes a never-published draft from a campaign that was published and
then hidden. There is no stored `status` column that could drift from those
facts.

## State diagram

Arrows labelled `(future)` are specified for future archive support and are not
implemented today.

```mermaid
stateDiagram-v2
    [*] --> draft: create
    draft --> published: publish
    published --> unpublished: unpublish
    unpublished --> published: republish
    draft --> archived: archive (future)
    unpublished --> archived: archive (future)
    archived --> draft: restore, never published (future)
    archived --> unpublished: restore, previously published (future)

    note right of draft
        Edit keeps the campaign in draft.
        Private until published.
    end note
    note right of published
        Edit keeps the campaign published.
        Changes are public immediately.
    end note
    note right of unpublished
        Edit keeps the campaign unpublished.
        Publication history is retained.
    end note
```

## Transition rules

| From | Action | To | Who may trigger | Implemented | Notes |
| --- | --- | --- | --- | --- | --- |
| `draft` | Edit | `draft` | Campaign maintainer | Yes | Saves configuration; remains private. |
| `draft` | Publish | `published` | Campaign maintainer | Yes | Requires a saved campaign and explicit confirmation in the dashboard. |
| `draft` | Archive | `archived` | Campaign maintainer | No (future) | Retires an abandoned draft without deleting it. |
| `published` | Edit | `published` | Campaign maintainer | Yes | Changes become public immediately; there is no staged revision. |
| `published` | Unpublish | `unpublished` | Campaign maintainer | Yes | Hides the campaign while preserving all details and history. |
| `unpublished` | Edit | `unpublished` | Campaign maintainer | Yes | Allows revisions before republishing. |
| `unpublished` | Publish | `published` | Campaign maintainer | Yes | Republish a previously hidden campaign. |
| `unpublished` | Archive | `archived` | Campaign maintainer | No (future) | Retires a hidden campaign while retaining its data. |
| `archived` | Restore | `draft` or `unpublished` | Campaign maintainer | No (future) | Returns to the prior hidden state based on publication history. |

### Deliberately rejected transitions

These requests are invalid and must not change state:

| Request | Reason |
| --- | --- |
| `draft` -> unpublish | A draft was never published; hiding it is meaningless. |
| `published` -> archive | A live campaign must be unpublished first. This prevents accidental retirement of a public campaign and keeps the end of public visibility in the publication audit trail. |
| `published` -> publish | Already published. The data layer treats a repeated visibility request as an idempotent no-op, not a transition. |
| `unpublished` -> unpublish | Already hidden. Idempotent no-op. |
| `archived` -> edit, publish, unpublish, or archive | Archived campaigns are read-only; the only allowed action is restore. |
| Any delete | Deletion is outside the lifecycle. Publication history deliberately blocks campaign-row deletion, and no delete route or permission exists. |

Repeating the current visibility (`published` -> publish or `unpublished` ->
unpublish) is accepted by the publication endpoint as a no-op: it returns
`changed: false`, appends no history row, and leaves the campaign unchanged.

## Actors and permissions

| Role | Definition | Lifecycle permissions |
| --- | --- | --- |
| Public visitor | Not signed in. | None. May view published campaigns only. |
| Signed-in non-maintainer | Signed in through Wikimedia OAuth but not listed in `CAMPAIGN_MAINTAINERS`. | None. May view published campaigns only. |
| Campaign maintainer | Signed in Wikimedia username listed in `CAMPAIGN_MAINTAINERS`. | All implemented transitions. Future archive/restore is also specified as maintainer-only. |
| System | Reserved for future automated jobs. | None today. No scheduled or automatic lifecycle transition exists. |

The campaign creator has no separate ownership role. Every campaign maintainer
can edit, publish, and unpublish every campaign. Publication and edit actors are
recorded by Wikimedia username.

The maintainer guard in `routes/campaign_management.py` redirects signed-out
users to login and returns HTTP 403 for signed-in non-maintainers. Campaign
changing POST requests also require the session CSRF token. See
[Campaign management permissions](campaign-permissions.md) for role assignment
and the full permission matrix.

## Invariants

1. Every campaign starts as a `draft`; creation never publishes directly.
2. A campaign is in exactly one lifecycle state.
3. `published` implies `is_published = 1` and public visibility.
4. `draft` and `unpublished` imply `is_published = 0` and no public visibility.
5. Publication history is append-only. Every real publish or unpublish records
   the acting maintainer and a UTC timestamp in
   `campaign_publication_history`.
6. Configuration edits increment `campaigns.revision`; publication changes do
   not. Edit and publication audit fields are kept separately.
7. Editing a published campaign takes effect immediately for the public. The
   lifecycle has no staged or pending revision.
8. Archived campaigns (future) are hidden from public and ordinary management
   listings and reject every action except restore.
9. Restoring an archived campaign returns it to `draft` if it has never been
   published, otherwise to `unpublished`. It never restores directly to
   `published`.
10. Delete is not a lifecycle transition.

## Review-state decision

**Decision: no separate persistent review state is needed.**

The current permission model has one campaign role: maintainer. A review state
would only make sense with a distinct reviewer/approver role, a queue of
submissions, and rules for requesting changes. None of those exist, and adding a
state that the same maintainer moves through would be self-review with extra
complexity and no additional control.

Review is provided inside the draft workflow instead:

- New campaigns are private drafts and are absent from public listings.
- Maintainers can use **Preview appearance** to inspect the saved campaign
  exactly as it would render, and can preview unsaved edits in a separate tab.
- Maintainers can use **Preview matching tasks** to sample up to five tasks
  produced by the campaign configuration before publishing.
- Publishing and unpublishing require an explicit confirmation dialog that
  states the visibility effect.
- Drafts and unpublished campaigns remain visible only to maintainers.

If Scout later introduces multi-person review, the agreed extension is a
`pending_review` state with `draft -> pending_review` (submit),
`pending_review -> draft` (request changes), and
`pending_review -> published` (approve), plus a reviewer role and new
permissions. That would require its own migration, routes, templates, and tests;
it must not be inferred from the current model.

## Existing campaigns and compatibility

The lifecycle is derived from data already stored, so no campaign row needs to
be rewritten:

| Existing data | Derived state |
| --- | --- |
| Legacy and seeded campaigns with `is_published = 1` | `published` |
| Maintainer-created drafts with `is_published = 0` and no publication history | `draft` |
| Campaigns unpublished through the dashboard with `is_published = 0` and at least one history row | `unpublished` |
| Any row with archive fields unset (all rows today) | Never `archived` |

Seed campaigns are published because `data/seed_campaigns.json` represents
public campaign definitions. A seeded campaign that is later unpublished keeps
its history and becomes `unpublished`; re-running the seed import does not
overwrite maintainer publication changes.

## Future archive implementation

When archive is implemented, the following work is required; until then the
state must not appear in the database or UI:

1. Add a migration with nullable `campaigns.archived_at` and
   `campaigns.archived_by` columns (and an index for archived filtering), or an
   equivalent explicit flag with audit fields. Existing rows remain unarchived.
2. Extend state derivation to check the archive marker first, passing
   `archived=True` to `derive_campaign_state()`.
3. Add maintainer-only archive and restore routes with CSRF protection. Archive
   sets the marker in the same transaction as any audit write; restore clears
   it and leaves `is_published = 0`.
4. Record archive and restore in the lifecycle audit trail. Publication history
   currently accepts only `published` and `unpublished`, so this requires a
   deliberate audit-table extension or migration rather than silently writing
   an unsupported action.
5. Hide archived campaigns from the public directory and the ordinary
   management list, or expose them only through an explicit archive view.
6. Update the permission matrix, dashboard controls, preview behavior, tests,
   and this document. Archive remains maintainer-only and never available to
   public visitors or signed-in non-maintainers.

## Related documentation

- [Campaign database schema](campaign-database-schema.md) — tables, audit
  fields, indexes, and migration history.
- [Campaign management permissions](campaign-permissions.md) — role assignment
  and authorization checks.
- [Database migrations](database-migrations.md) — applying and rolling back
  schema changes.
