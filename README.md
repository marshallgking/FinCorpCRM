# FinCorpCRM

A minimal single-user CRM written in Python/Flask.

This application allows you to define a pipeline of stages ("funnel") and track prospects as they move from initial contact through to a deal agreement. Interactions with each prospect are recorded as text notes or email bodies with timestamps.

## Features

* Configurable funnel stages (see `STAGES` list in `app.py`).
* Add, view, and move prospects between stages.
* Log free-form notes and copy-paste emails on the prospect detail page.
* Simple web API for logging external messages (e.g. emails forwarded from Gmail).

## Running the app

```bash
python -m venv venv
venv\Scripts\activate    # Windows
pip install -r requirements.txt
python app.py
```

Open http://localhost:5000 in your browser.

The database is a lightweight SQLite file `crm.db` created automatically by SQLAlchemy.

## Logging emails

Two approaches are possible:

1. **Forward messages to the `/email` endpoint**.  Configure a mail rule or use a third-party service (e.g. Zapier) to POST JSON of the form:
   ```json
   { "prospect_id": 1, "body": "Email contents here" }
   ```
   The endpoint will create an interaction for the given prospect.

2. **Use the Gmail API** (recommended for tighter integration).
   You can use the `google-api-python-client` library to fetch messages and insert records programmatically.  This repository does not include the OAuth setup, but you can add it and call the `/email` endpoint or write directly to the database.  See [Google's Python quickstart](https://developers.google.com/gmail/api/quickstart/python) for details.

To enable API support, install `google-api-python-client` and follow the Gmail API docs.  A simple script could poll messages from a label and log them into the CRM.

## Extending the application

* Add user authentication if multiple users are required.
* Replace SQLite with PostgreSQL or another database via SQLAlchemy URI.
* Add richer parsing of email headers, attachments, etc.
* Implement search, filtering, or export features.


---

This project is a starting point and intended to meet the requirements described by the user:

> simple CRM, single user, funnel stages, manual movement between stages, tracking of interactions via email or notes, Gmail logging via forwarding or API, two main interface pages (prospect history and funnel overview).

Feedback or improvements are welcome!
