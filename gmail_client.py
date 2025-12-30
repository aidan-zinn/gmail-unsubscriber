"""Gmail API client for authenticating and fetching emails."""

import os
import pickle
import time
from datetime import datetime, timedelta
from typing import Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

SCOPES = ['https://www.googleapis.com/auth/gmail.modify']
TOKEN_FILE = 'token.json'
CREDENTIALS_FILE = 'credentials.json'


class GmailClient:
    """Client for interacting with Gmail API."""

    def __init__(self, credentials_path: str = CREDENTIALS_FILE):
        self.credentials_path = credentials_path
        self.service = None
        self._authenticate()

    def _authenticate(self):
        """Authenticate with Gmail API using OAuth 2.0."""
        creds = None

        # Check for existing token
        if os.path.exists(TOKEN_FILE):
            with open(TOKEN_FILE, 'rb') as token:
                creds = pickle.load(token)

        # Refresh or get new credentials
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                if not os.path.exists(self.credentials_path):
                    raise FileNotFoundError(
                        f"Missing {self.credentials_path}. "
                        "Please download OAuth credentials from Google Cloud Console. "
                        "See README.md for instructions."
                    )
                flow = InstalledAppFlow.from_client_secrets_file(
                    self.credentials_path, SCOPES
                )
                creds = flow.run_local_server(port=0)

            # Save credentials for next run
            with open(TOKEN_FILE, 'wb') as token:
                pickle.dump(creds, token)

        self.service = build('gmail', 'v1', credentials=creds)

    def search_emails(self, query: str, max_results: int = 500) -> list[dict]:
        """
        Search for emails matching query.

        Args:
            query: Gmail search query string
            max_results: Maximum number of emails to fetch

        Returns:
            List of message dictionaries with headers and metadata
        """
        messages = []
        page_token = None

        while len(messages) < max_results:
            result = self.service.users().messages().list(
                userId='me',
                q=query,
                maxResults=min(100, max_results - len(messages)),
                pageToken=page_token
            ).execute()

            if 'messages' not in result:
                break

            messages.extend(result['messages'])
            page_token = result.get('nextPageToken')

            if not page_token:
                break

        return messages

    def get_message(self, message_id: str, format: str = 'metadata') -> dict:
        """
        Get a specific message by ID.

        Args:
            message_id: The message ID
            format: 'full', 'metadata', or 'minimal'

        Returns:
            Message dictionary
        """
        return self.service.users().messages().get(
            userId='me',
            id=message_id,
            format=format,
            metadataHeaders=['From', 'Subject', 'List-Unsubscribe', 'List-Unsubscribe-Post']
        ).execute()

    def get_message_body(self, message_id: str) -> Optional[str]:
        """Get the HTML or plain text body of a message."""
        msg = self.service.users().messages().get(
            userId='me',
            id=message_id,
            format='full'
        ).execute()

        payload = msg.get('payload', {})
        return self._extract_body(payload)

    def _extract_body(self, payload: dict) -> Optional[str]:
        """Recursively extract body from message payload."""
        import base64

        # Check for direct body
        body = payload.get('body', {})
        if body.get('data'):
            return base64.urlsafe_b64decode(body['data']).decode('utf-8', errors='ignore')

        # Check parts
        parts = payload.get('parts', [])
        for part in parts:
            mime_type = part.get('mimeType', '')
            if mime_type == 'text/html':
                data = part.get('body', {}).get('data')
                if data:
                    return base64.urlsafe_b64decode(data).decode('utf-8', errors='ignore')
            elif mime_type.startswith('multipart/'):
                result = self._extract_body(part)
                if result:
                    return result

        # Fallback to plain text
        for part in parts:
            if part.get('mimeType') == 'text/plain':
                data = part.get('body', {}).get('data')
                if data:
                    return base64.urlsafe_b64decode(data).decode('utf-8', errors='ignore')

        return None

    def get_marketing_emails_query(self, days_back: int = 365) -> str:
        """Build query for finding marketing emails from past N days."""
        date_cutoff = (datetime.now() - timedelta(days=days_back)).strftime('%Y/%m/%d')
        return f'after:{date_cutoff} (category:promotions OR unsubscribe)'

    def get_email_count(self) -> int:
        """Get total number of emails in the mailbox."""
        profile = self.service.users().getProfile(userId='me').execute()
        return profile.get('messagesTotal', 0)

    def search_emails_from_sender(self, sender_email: str) -> list[dict]:
        """Search for all emails from a specific sender."""
        query = f'from:{sender_email}'
        return self.search_emails(query, max_results=5000)

    def trash_message(self, message_id: str) -> dict:
        """Move a message to trash."""
        return self.service.users().messages().trash(
            userId='me',
            id=message_id
        ).execute()

    def batch_get_messages(self, message_ids: list[str], progress_callback=None) -> list[dict]:
        """
        Fetch multiple messages in batches (100 per batch request).

        Args:
            message_ids: List of message IDs to fetch
            progress_callback: Optional callback(current, total) for progress

        Returns:
            List of message dictionaries
        """
        messages = []
        total = len(message_ids)
        batch_size = 100

        def create_callback(msg_list):
            def callback(request_id, response, exception):
                if exception is None:
                    msg_list.append(response)
            return callback

        for batch_start in range(0, total, batch_size):
            batch_end = min(batch_start + batch_size, total)
            batch_ids = message_ids[batch_start:batch_end]

            # Retry batch with exponential backoff
            for attempt in range(5):
                try:
                    batch = self.service.new_batch_http_request()
                    batch_messages = []

                    for msg_id in batch_ids:
                        request = self.service.users().messages().get(
                            userId='me',
                            id=msg_id,
                            format='metadata',
                            metadataHeaders=['From', 'Subject', 'List-Unsubscribe', 'List-Unsubscribe-Post']
                        )
                        batch.add(request, callback=create_callback(batch_messages))

                    batch.execute()
                    messages.extend(batch_messages)
                    break
                except HttpError as e:
                    if e.resp.status == 403 and 'rateLimitExceeded' in str(e):
                        wait_time = (2 ** attempt) + 1
                        time.sleep(wait_time)
                    else:
                        raise

            if progress_callback:
                progress_callback(batch_end, total)

        return messages

    def batch_trash_messages(self, message_ids: list[str], progress_callback=None) -> int:
        """
        Move multiple messages to trash using batch requests (100 per batch).

        Args:
            message_ids: List of message IDs to trash
            progress_callback: Optional callback(current, total) for progress

        Returns:
            Number of successfully trashed messages
        """
        success_count = 0
        total = len(message_ids)
        batch_size = 100

        def create_callback(counter):
            def callback(request_id, response, exception):
                if exception is None:
                    counter['count'] += 1
            return callback

        for batch_start in range(0, total, batch_size):
            batch_end = min(batch_start + batch_size, total)
            batch_ids = message_ids[batch_start:batch_end]

            # Retry batch with exponential backoff
            for attempt in range(5):
                try:
                    batch = self.service.new_batch_http_request()
                    counter = {'count': 0}

                    for msg_id in batch_ids:
                        request = self.service.users().messages().trash(
                            userId='me',
                            id=msg_id
                        )
                        batch.add(request, callback=create_callback(counter))

                    batch.execute()
                    success_count += counter['count']
                    break
                except HttpError as e:
                    if e.resp.status == 403 and 'rateLimitExceeded' in str(e):
                        wait_time = (2 ** attempt) + 1
                        time.sleep(wait_time)
                    else:
                        raise

            if progress_callback:
                progress_callback(batch_end, total)

        return success_count
