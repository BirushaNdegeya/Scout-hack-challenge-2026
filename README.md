# Scout

Scout helps editors find missing Wikidata information and turn it into small editing tasks.

## User guide

For instructions on using Scout—including the country, topic, and missing-property
filters, task cards, pagination, and the Wikidata editing workflow—see the
[Scout User Guide](https://meta.wikimedia.org/wiki/Scout:_A_User_Guide_to_Finding_and_Completing_Wikidata_Tasks).

## Quick start

### Windows PowerShell

```powershell
cd path\to\Scout-hack-challenge-2026
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
python -m database.init_db
python app.py
```

### macOS/Linux

```bash
cd path/to/Scout-hack-challenge-2026
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m database.init_db
python app.py
```

`database.init_db` creates the schema and imports the published campaign
definitions from `data/seed_campaigns.json`. To repeat the campaign import
later, run `python -m database.seed_campaigns`; rerunning it updates the same
campaign IDs and task-type assignments without adding duplicates.

Open <http://127.0.0.1:5000> in your browser.

The current homepage searches for **Nigerian musicians missing dates of birth**. Scout queries Wikidata directly when you click **Find tasks**.

## Run tests

With the virtual environment activated:

```bash
python -m pytest
```

The tests use mocked Wikidata responses and do not require network access.

## Optional Wikimedia login

Browsing works without login. To enable Wikimedia OAuth locally, set:

```powershell
$env:SECRET_KEY="replace-with-a-random-secret"
$env:WIKIMEDIA_CLIENT_SECRET="your-client-secret"
$env:WIKIMEDIA_REDIRECT_URI="your-registered-callback-url"
```

The OAuth callback must be registered with Wikimedia. Never commit the client secret.

## Interface languages

The language selector in the header lists every language that has a file in
`translations/`. The choice is remembered in a `scout_lang` cookie. Without
one, Scout uses the browser's preferred language, and `?uselang=fr` previews a
language for a single page view. Unsupported languages fall back to English, and
so do messages missing from a translation.

To add a language, copy `translations/en.json` to `translations/<code>.json`.
Set `@metadata.name` to the language's own name (for example `Hausa`) and
`@metadata.dir` to `ltr` or `rtl`, then translate the values. `qqq.json`
explains what each message is for.

## Label languages

Task cards show each Wikidata item's label in the interface language. The task
API takes `?lang=<code>`, for example `/api/tasks/?country=Q1033&topic=writers&type=missing_birthdate&lang=yo`.
Only codes listed in `LABEL_LANGUAGES` in `services/property_catalog.py` are
accepted; any other value uses the server default. That default is English
unless `SCOUT_LABEL_LANGUAGE` is set to a listed code.

A label is looked up in a fixed order: the selected language, then Wikidata's
language-neutral `mul` label, then English, then the stored label, then the
QID. Each task reports where its label came from in `labelLanguage`. When a
card shows another language's label, a small badge such as `EN` marks it, a
hint that the item still needs a label in your language.

## If tasks do not load

1. Confirm the app is running from this repository directory.
2. Check that port `5000` is not being used by another Scout process.
3. Try the API directly: <http://127.0.0.1:5000/api/tasks/countries>
4. Check the terminal for Wikidata Query Service errors.

## Main files

- `app.py` — starts the Flask application.
- `templates/index.html` — finder page.
- `routes/tasks.py` — task API.
- `data/seed_campaigns.json` — published campaign definitions.
- `database/seed_campaigns.py` — repeatable campaign database import.
- `services/property_catalog.py` — topics and missing-property definitions.
- `services/sparql_builder.py` — Wikidata queries.
- `data/tasks.db` — local SQLite database.
User Guide 

## Campaign API Documentation

Scout provides API endpoints for listing available campaigns and retrieving tasks from a selected campaign.

### 1. List campaigns

**Endpoint:** `GET /api/tasks/campaigns`

This endpoint returns published campaigns by default.

**Optional query parameters:**

- `status`: Filter campaigns by status (`draft`, `published`, `unpublished`, or `archived`).
- `search`: Search campaign names and descriptions.

**Example request:**

```http
GET /api/tasks/campaigns
```

To filter by status:

```http
GET /api/tasks/campaigns?status=published
```

To search for a campaign:

```http
GET /api/tasks/campaigns?search=African
```

**Response:**

The endpoint returns a JSON array of campaign objects. Each campaign contains:

- `id`: Unique campaign identifier.
- `name`: Campaign name.
- `description`: Campaign description.
- `country`: Campaign country.
- `geographic_scope`: Geographic coverage.
- `topic`: Campaign topic.
- `status`: Campaign status.
- `task_types`: List of task types included in the campaign.

### 2. Run a campaign

**Endpoint:** `GET /api/tasks/campaign/<campaign_id>`

Replace `<campaign_id>` with the ID of the campaign you want to run.

**Optional query parameters:**

- `cursor`: Identifies where the next page of tasks should begin.
- `limit`: Number of tasks to retrieve. The value must be between 1 and the configured `QUERY_LIMIT`.

**Example request:**

```http
GET /api/tasks/campaign/nigerian_musicians
```

To request one task per page:

```http
GET /api/tasks/campaign/nigerian_musicians?limit=1
```

**Successful response:**

The endpoint returns a JSON object containing:

- `tasks`: List of retrieved tasks.
- `nextCursor`: Cursor for retrieving the next page, or `null` when there is no next page.
- `hasMore`: Indicates whether more tasks are available.
- `discovering`: Indicates that Scout is still discovering tasks when the first page is empty.

**Example response:**

```json
{
  "tasks": [],
  "nextCursor": null,
  "hasMore": false,
  "discovering": true
}
```

### 3. Empty task pools

A campaign may not have tasks immediately available.

When the first page contains no tasks, the endpoint still returns HTTP `200 OK` with an empty `tasks` array and `discovering: true`.

Scout queues a refresh for the relevant task pools. This does not mean the campaign request has failed.

### 4. Error responses

The campaign endpoint can return the following errors:

| HTTP status | Error message | Meaning |
|---|---|---|
| 400 | `Invalid campaign cursor` | The cursor is invalid or negative. |
| 400 | `Invalid campaign limit` | The limit is not a valid integer. |
| 400 | `Campaign limit must be between 1 and ...` | The limit is outside the allowed range. |
| 404 | `Campaign not found` | The requested campaign does not exist or is not available. |
| 500 | `Campaign country could not be resolved` | Scout could not resolve the campaign country. |
| 500 | `Campaign failed` | An unexpected error occurred while retrieving campaign tasks. |

Error responses are returned as JSON objects containing an `error` field.

### 5. Pagination

When more tasks are available, use the `nextCursor` value from the previous response to request the next page.

For example:

```http
GET /api/tasks/campaign/nigerian_musicians?limit=1&cursor=123
```

Replace `123` with the actual `nextCursor` returned by the previous response.

Continue requesting pages until `hasMore` is `false` or `nextCursor` is `null`.

### 6. Implementation references

The campaign API is implemented and tested in:

- `routes/tasks.py` — Campaign API routes and responses.
- `services/campaigns.py` — Campaign retrieval and filtering.
- `tests/test_api.py` — API tests and expected behaviour.
- 
