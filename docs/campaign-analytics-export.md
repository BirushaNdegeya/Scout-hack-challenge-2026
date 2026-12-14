# Campaign analytics export

## Access

The CSV is available at `/campaigns/manage/analytics.csv` and from the campaign
management dashboard. A signed-in Wikimedia user must also be listed in
`CAMPAIGN_MAINTAINERS`. Signed-out users are sent to login and other users
receive HTTP 403. The response is marked private, non-cacheable, and
non-indexable.

## Dashboard and export

The maintainer-only analytics dashboard shows campaign-level views, task opens,
and completions, plus a task-type breakdown of completions for each campaign.
The CSV download remains a single aggregate row per campaign.

Each CSV row contains a campaign's stable ID, current publication status, UTC
reporting period, and aggregate counts:

- **Campaign views** count requests to a published campaign's public detail
  page. Reloads and automated requests are included; views are not deduplicated.
- **Task opens** count valid, signed-in task-link tracking requests from a
  campaign page. This records a click attempt, not confirmation that Wikidata
  loaded.
- **Task completions** count cached task records whose `resolved_at` timestamp
  falls within the reporting period and whose country, topic, and task type
  match that campaign. This is a task-resolution count, not a contributor
  attribution or a claim that a particular edit came from Scout.

The report covers the current UTC date and the previous 89 UTC dates. A resolved
task may match more than one campaign and will be counted once for each matching
campaign.

## Privacy and retention

The CSV has campaign-level totals only. It does not contain usernames, QIDs,
task URLs, IP addresses, comments, OAuth tokens, or other session credentials.
View/open counters are stored as `(campaign, metric, UTC date, count)`; no
per-event user or request record is created for these analytics. The daily
aggregate rows are retained for 90 UTC calendar days and older rows are deleted
when analytics are recorded or the export is generated.

Existing `scout_visits` records remain separate because the contributions page
uses them to show a signed-in editor their Scout-opened items. That table
contains username, QID, and first-seen time, is not read by this export, and has
no automatic expiry in the current application. Existing task-cache resolution
records are also retained according to the task cache's existing behavior;
refreshes can clear a task's `resolved_at` value, so completion totals are
cache-derived and may undercount earlier resolutions. The export only counts
resolution timestamps inside its 90-day window.

OAuth access tokens are used only during sign-in and are not stored in the
session or included in analytics.
