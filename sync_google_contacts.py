"""
sync_google_contacts.py
=======================
Syncs two things from Google into FinCorpCRM, both using the label 'AddtoCRM':

1. CONTACTS  — Any Google Contact tagged with the 'AddtoCRM' label is imported
               as a new Prospect (skipped if already present in the CRM).

2. EMAILS    — Any Gmail message labelled 'AddtoCRM' is logged to the
               communication history of the matching Prospect.  If no matching
               Prospect exists (matched by email address), one is created from
               the email headers.  The label is removed from the Gmail message
               after successful processing so it is not imported again.

Usage
-----
    python sync_google_contacts.py

First run: your browser will open for a Google OAuth consent screen.
Subsequent runs: token.json is reused and refreshed automatically.

NOTE
----
If you ran an earlier version of this script, delete token.json before running
again — the required OAuth scopes have changed (Gmail access was added).

Prerequisites
-------------
* credentials.json in this directory (Desktop app credentials from Google
  Cloud Console with both the People API and Gmail API enabled).
* pip install -r requirements.txt
"""

import base64
import os
import sys
from datetime import datetime, timezone
from email.utils import parseaddr, parsedate_to_datetime

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app import app, STAGES
from models import db, Prospect, Interaction

SCOPES = [
    'https://www.googleapis.com/auth/contacts.readonly',
    'https://www.googleapis.com/auth/gmail.modify',  # read messages + remove label
]

CREDENTIALS_FILE = 'credentials.json'
TOKEN_FILE = 'token.json'
TARGET_LABEL = 'AddtoCRM'


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

def _get_services():
    """Authenticate and return (people_service, gmail_service)."""
    creds = None

    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
        # creds.scopes can be None for tokens created by older library versions,
        # so treat None as an empty set — this forces re-auth whenever any
        # required scope is not explicitly recorded in the token file.
        granted = creds.scopes or set()
        if not set(SCOPES).issubset(granted):
            print("Saved token does not cover all required scopes — re-authenticating...")
            creds = None

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:
                creds = None  # force re-auth below

    if not creds or not creds.valid:
        if not os.path.exists(CREDENTIALS_FILE):
            print(f"\nERROR: '{CREDENTIALS_FILE}' not found.")
            print("Download it from Google Cloud Console → APIs & Services → Credentials.")
            sys.exit(1)
        flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
        creds = flow.run_local_server(port=0)
        with open(TOKEN_FILE, 'w') as fh:
            fh.write(creds.to_json())

    people = build('people', 'v1', credentials=creds)
    gmail = build('gmail', 'v1', credentials=creds)
    return people, gmail


# ---------------------------------------------------------------------------
# Contact sync
# ---------------------------------------------------------------------------

def _find_contact_group(people_service, name):
    """Return the resourceName of the contact group with the given name, or None."""
    page_token = None
    while True:
        kwargs = {'pageSize': 200}
        if page_token:
            kwargs['pageToken'] = page_token
        result = people_service.contactGroups().list(**kwargs).execute()
        for group in result.get('contactGroups', []):
            if group.get('name') == name:
                return group['resourceName']
        page_token = result.get('nextPageToken')
        if not page_token:
            break
    return None


def _group_members(people_service, group_resource_name):
    group = people_service.contactGroups().get(
        resourceName=group_resource_name,
        maxMembers=1000,
    ).execute()
    return group.get('memberResourceNames', [])


def _fetch_people_details(people_service, resource_names):
    people = []
    for i in range(0, len(resource_names), 200):
        chunk = resource_names[i:i + 200]
        result = people_service.people().getBatchGet(
            resourceNames=chunk,
            personFields='names,emailAddresses,phoneNumbers,organizations',
        ).execute()
        for resp in result.get('responses', []):
            person = resp.get('person')
            if person:
                people.append(person)
    return people


def _person_to_fields(person):
    names = person.get('names', [])
    emails = person.get('emailAddresses', [])
    phones = person.get('phoneNumbers', [])
    orgs = person.get('organizations', [])
    return dict(
        first_name=names[0].get('givenName', '').strip() if names else '',
        surname=(names[0].get('familyName', '').strip() or None) if names else None,
        email=(emails[0].get('value', '').strip() or None) if emails else None,
        phone=(phones[0].get('value', '').strip() or None) if phones else None,
        company=(orgs[0].get('name', '').strip() or None) if orgs else None,
    )


def _find_prospect_by_contact(fields):
    """Match by email first, then by exact name."""
    if fields['email']:
        match = Prospect.query.filter(
            Prospect.email.ilike(fields['email'])
        ).first()
        if match:
            return match
    return Prospect.query.filter_by(
        first_name=fields['first_name'],
        surname=fields['surname'],
    ).first()


def sync_contacts(people_service):
    print("\n── Contact sync ────────────────────────────────")

    group_rn = _find_contact_group(people_service, TARGET_LABEL)
    if not group_rn:
        print(f"No Google Contacts label '{TARGET_LABEL}' found — skipping.")
        print("Create the label in contacts.google.com and tag contacts to import.")
        return

    member_rns = _group_members(people_service, group_rn)
    if not member_rns:
        print(f"'{TARGET_LABEL}' contact label is empty.")
        return

    print(f"Found {len(member_rns)} contact(s) tagged '{TARGET_LABEL}'.")
    people = _fetch_people_details(people_service, member_rns)

    added = skipped = errors = 0
    with app.app_context():
        for person in people:
            fields = _person_to_fields(person)
            display = f"{fields['first_name']} {fields['surname'] or ''}".strip()

            if not fields['first_name']:
                print(f"  [skip] Contact has no name.")
                skipped += 1
                continue

            if _find_prospect_by_contact(fields):
                print(f"  [skip] Already in CRM: {display}")
                skipped += 1
                continue

            try:
                p = Prospect(
                    first_name=fields['first_name'],
                    surname=fields['surname'],
                    email=fields['email'],
                    phone=fields['phone'],
                    company=fields['company'],
                    stage=STAGES[0],
                )
                db.session.add(p)
                db.session.commit()
                suffix = f" <{fields['email']}>" if fields['email'] else ''
                print(f"  [added] {display}{suffix}")
                added += 1
            except Exception as exc:
                db.session.rollback()
                print(f"  [error] {display}: {exc}")
                errors += 1

    print(f"Contacts: {added} added, {skipped} skipped, {errors} errors.")


# ---------------------------------------------------------------------------
# Email sync
# ---------------------------------------------------------------------------

def _own_email(gmail_service):
    """Return the authenticated user's email address (lower-cased)."""
    profile = gmail_service.users().getProfile(userId='me').execute()
    return profile['emailAddress'].lower()


def _find_gmail_label(gmail_service, name):
    """Return the Gmail label ID for the given label name, or None."""
    result = gmail_service.users().labels().list(userId='me').execute()
    for label in result.get('labels', []):
        if label.get('name') == name:
            return label['id']
    return None


def _list_labelled_messages(gmail_service, label_id):
    """Return all message stubs [{id, threadId}] carrying the label."""
    messages = []
    page_token = None
    while True:
        kwargs = {'userId': 'me', 'labelIds': [label_id], 'maxResults': 500}
        if page_token:
            kwargs['pageToken'] = page_token
        result = gmail_service.users().messages().list(**kwargs).execute()
        messages.extend(result.get('messages', []))
        page_token = result.get('nextPageToken')
        if not page_token:
            break
    return messages


def _fetch_message(gmail_service, msg_id):
    return gmail_service.users().messages().get(
        userId='me', id=msg_id, format='full'
    ).execute()


def _extract_plain_text(payload):
    """Recursively extract the plaintext body from a Gmail message payload."""
    if payload.get('mimeType') == 'text/plain':
        data = payload.get('body', {}).get('data', '')
        if data:
            return base64.urlsafe_b64decode(data + '==').decode('utf-8', errors='replace')
    for part in payload.get('parts', []):
        result = _extract_plain_text(part)
        if result:
            return result
    return ''


def _split_display_name(display_name):
    """Turn 'John Smith' into ('John', 'Smith'). Returns (first, surname_or_None)."""
    parts = display_name.strip().split(None, 1)
    if not parts:
        return '', None
    return parts[0], (parts[1] if len(parts) > 1 else None)


def _remove_label(gmail_service, msg_id, label_id):
    gmail_service.users().messages().modify(
        userId='me',
        id=msg_id,
        body={'removeLabelIds': [label_id]},
    ).execute()


def sync_emails(gmail_service):
    print("\n── Email sync ──────────────────────────────────")

    me = _own_email(gmail_service)
    print(f"Authenticated as: {me}")

    label_id = _find_gmail_label(gmail_service, TARGET_LABEL)
    if not label_id:
        print(f"No Gmail label '{TARGET_LABEL}' found — skipping.")
        print("In Gmail, create the label and apply it to messages you want to log.")
        return

    stubs = _list_labelled_messages(gmail_service, label_id)
    if not stubs:
        print(f"No messages labelled '{TARGET_LABEL}'.")
        return

    print(f"Found {len(stubs)} message(s) labelled '{TARGET_LABEL}'.")
    logged = skipped = errors = 0

    with app.app_context():
        for stub in stubs:
            msg_id = stub['id']

            try:
                message = _fetch_message(gmail_service, msg_id)
            except HttpError as exc:
                print(f"  [error] Could not fetch message {msg_id}: {exc}")
                errors += 1
                continue

            # ── Parse headers ──────────────────────────────────────────────
            headers = {
                h['name']: h['value']
                for h in message['payload'].get('headers', [])
            }
            from_header = headers.get('From', '')
            to_header = headers.get('To', '')
            subject = headers.get('Subject', '(no subject)')
            date_str = headers.get('Date', '')

            from_name, from_addr = parseaddr(from_header)
            to_name, to_addr = parseaddr(to_header)
            from_addr = from_addr.strip().lower()
            to_addr = to_addr.strip().lower()

            # ── Identify the prospect's address (the side that isn't us) ──
            if from_addr and from_addr != me:
                contact_addr = from_addr
                contact_name = from_name.strip()
            elif to_addr and to_addr != me:
                contact_addr = to_addr
                contact_name = to_name.strip()
            else:
                print(f"  [skip] Cannot identify a prospect address in this message.")
                skipped += 1
                continue

            # ── Parse send timestamp ───────────────────────────────────────
            try:
                email_dt = parsedate_to_datetime(date_str)
                email_dt_utc = email_dt.astimezone(timezone.utc).replace(tzinfo=None)
            except Exception:
                email_dt_utc = datetime.utcnow()

            # ── Extract body ───────────────────────────────────────────────
            body = _extract_plain_text(message['payload']).strip()

            interaction_text = (
                f"Subject: {subject}\n"
                f"From:    {from_header}\n"
                f"To:      {to_header}\n"
                f"Date:    {date_str}\n"
                f"\n"
                f"{body}"
            )

            # ── Find or create the matching Prospect ───────────────────────
            prospect = Prospect.query.filter(
                Prospect.email.ilike(contact_addr)
            ).first()

            if not prospect:
                first_name, surname = _split_display_name(contact_name)
                if not first_name:
                    # Fall back to the username part of the email address
                    first_name = contact_addr.split('@')[0]

                prospect = Prospect(
                    first_name=first_name,
                    surname=surname,
                    email=contact_addr,
                    phone=None,
                    company=None,
                    stage=STAGES[0],
                )
                db.session.add(prospect)
                db.session.flush()  # assign prospect.id before adding interaction
                print(f"  [new prospect] {prospect.full_name} <{contact_addr}>")

            # ── Save the interaction ───────────────────────────────────────
            interaction = Interaction(
                prospect_id=prospect.id,
                text=interaction_text,
                timestamp=email_dt_utc,
            )
            db.session.add(interaction)

            try:
                db.session.commit()
                _remove_label(gmail_service, msg_id, label_id)
                print(f"  [logged] '{subject}' → {prospect.full_name}")
                logged += 1
            except Exception as exc:
                db.session.rollback()
                print(f"  [error] Could not save '{subject}': {exc}")
                errors += 1

    print(f"Emails: {logged} logged, {skipped} skipped, {errors} errors.")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def sync():
    print("Connecting to Google APIs...")
    try:
        people_service, gmail_service = _get_services()
    except Exception as exc:
        print(f"Authentication failed: {exc}")
        sys.exit(1)

    sync_contacts(people_service)
    sync_emails(gmail_service)

    print("\nAll done.")


if __name__ == '__main__':
    sync()
