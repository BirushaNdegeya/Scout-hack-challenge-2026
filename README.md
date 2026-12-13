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


## Troubleshooting

Use the checks below when Scout does not start, returns no tasks, or has
problems connecting to Wikidata or Wikimedia.

### 1. Application startup failures

**Symptoms:** The application does not start, reports a missing module,
or displays an error about port `5000`.

**Diagnostic commands:**

Run these commands from the Scout repository directory, with the virtual
environment activated:

```bash
python --version
pip install -r requirements.txt -r requirements-dev.txt
python app.py
```

On Windows PowerShell, check whether port `5000` is already in use:

```powershell
Get-NetTCPConnection -LocalPort 5000 -State Listen
```

On macOS or Linux, use:

```bash
lsof -i :5000
```

**Safe corrective actions:**

- Install the project dependencies if a module is missing.
- Confirm that you are running the application from the repository directory.
- If another process is using port `5000`, identify it before stopping it.
- Do not terminate an unfamiliar process just to free the port.

### 2. Empty task results

**Symptoms:** Scout loads successfully but displays no tasks.

**Diagnostic command:**

```bash
curl -i http://127.0.0.1:5000/api/tasks/countries
```

**Safe corrective actions:**

- Confirm that the API responds successfully.
- Try a different country, topic, or property filter.
- Check the application terminal for errors.
- Allow Scout time to discover tasks for the selected filters.
- Confirm that the selected filters are supported by the property catalog.

An empty result does not necessarily mean the application is broken.

### 3. Wikidata Query Service (WDQS) timeouts

**Symptoms:** Task searches take too long or fail because Wikidata
does not respond in time.

**Diagnostic commands:**

Check whether the Wikidata Query Service endpoint is reachable:

```bash
curl -I https://query.wikidata.org/sparql
```

Also check the application terminal for connection or timeout errors.

**Safe corrective actions:**

- Check your internet connection.
- Wait briefly before trying the search again.
- Avoid repeatedly sending the same request in quick succession.
- Try again later if the Wikidata Query Service is temporarily unavailable.

### 4. Database-path errors

**Symptoms:** Scout reports that it cannot open or access its SQLite database.

**Diagnostic command:**

```bash
python -c "from database.db import get_db_path; from pathlib import Path; p = Path(get_db_path()); print('Database:', p); print('Parent exists:', p.parent.exists()); print('Parent writable:', p.parent.is_dir())"
```

**Safe corrective actions:**

- Confirm that the database directory exists.
- Ensure the application has permission to access the directory.
- Check whether `SCOUT_DB_PATH` points to the intended database location.
- If using a custom path, ensure its parent directory exists and is writable.
- Do not delete the existing database to fix a path error, as it may contain saved task data.

By default, Scout stores its database at `data/tasks.db`.

### 5. Wikimedia OAuth configuration failures

**Symptoms:** Wikimedia sign-in fails, the callback returns an error,
or users cannot complete authentication.

**Diagnostic command:**

On Windows PowerShell:

```powershell
Get-ChildItem Env:SECRET_KEY,Env:WIKIMEDIA_CLIENT_ID,Env:WIKIMEDIA_CLIENT_SECRET,Env:WIKIMEDIA_REDIRECT_URI
```

On macOS or Linux:

```bash
python -c "import os; keys=['SECRET_KEY','WIKIMEDIA_CLIENT_ID','WIKIMEDIA_CLIENT_SECRET','WIKIMEDIA_REDIRECT_URI']; print('\n'.join(f'{key}: {bool(os.environ.get(key))}' for key in keys))"
```

**Safe corrective actions:**

- Set the required OAuth environment variables.
- Confirm that the client ID and client secret match the registered Wikimedia application.
- Ensure that the redirect URI matches the callback registered with Wikimedia.
- Set a stable `SECRET_KEY` for local sessions.
- Never publish or commit your Wikimedia client secret.

Browsing Scout does not require Wikimedia login. OAuth is only needed for sign-in features.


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
