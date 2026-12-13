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

## Description languages

The "missing description" task looks for a description in the same language,
so a Yoruba visitor gets items that have no Yoruba description, even when they
already have an English one. The SPARQL filter (`FILTER(LANG(?itemDescription) = "yo")`)
and the Wikidata API check both take the validated `?lang=` value, so they
always agree. Each task reports the language in `gapLanguage` (`null` for gaps
that do not depend on a language). Cards show it after the property, for
example "Description · Yoruba", and open Wikidata with `uselang` set to that
language so its description box comes first.

The shared task pool is discovered in English (`POOL_LANGUAGE`). When the pool
is used for another language, its tasks are checked again in that language.
Items that already have a description there are hidden, but they stay open in
the pool for English.

A rule can be pinned to one language with `GenerationRule(language="fr")`.
That language must be listed in `LABEL_LANGUAGES`.

## Property applicability

Scout uses topics, entity types, and property applicability to determine which
missing-information tasks can be offered to contributors.

### Topics and entity types

A topic represents a subject area that Scout searches for, such as musicians,
writers, politicians, actors, and footballers. An entity type describes the
kind of Wikidata item associated with a topic. The current configuration uses
the `person` entity type, representing a human being (`Q5`).

Each topic definition specifies its supported entity types. This allows Scout
to determine which properties are relevant to items returned for that topic.

### How property applicability works

Each `PropertyDef` contains `entity_types` and `topics`:

- `entity_types` specifies the kinds of Wikidata items to which the property
  applies.
- `topics` specifies the topics for which the property is relevant.
- `topics=None` means the property can apply across all compatible topics.
- A property must match both the entity type and topic to be applicable.

Scout uses this information to determine which properties can be selected for a
topic and which task types can be generated.

### Working example

`missing_genre` in `services/property_catalog.py` is a working example. It
uses Wikidata property `P136` (genre), applies to the `musicians` topic, and
uses the `missing_claim` generation rule. Scout can therefore identify
musicians whose Wikidata items do not have a genre statement.

### Unsupported rules stay hidden

A property can be registered in the catalog without being available to
contributors. For example, a property using an unimplemented `future_rule`
will not appear in task selectors or discovery results.

`IMPLEMENTED_RULE_KINDS` lists the rule types with both query-generation and
validation support. The `implemented_properties()` function filters the
catalog to properties ready for use. Keeping unsupported rules hidden prevents
Scout from presenting tasks it cannot correctly generate or verify, while
allowing future properties to be registered safely.

## Campaign management

To manage campaign visibility, configure the comma-separated
`CAMPAIGN_MAINTAINERS` environment variable with authorized Wikimedia
usernames. Maintainers must sign in through Wikimedia OAuth, then use
`/campaigns/manage` to unpublish or republish campaigns. Publication changes
are retained in the database history.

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
