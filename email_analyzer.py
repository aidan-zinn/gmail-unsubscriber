"""Analyze emails to detect marketing messages and extract unsubscribe links."""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from bs4 import BeautifulSoup


@dataclass
class MarketingSender:
    """Represents a sender of marketing emails."""
    email: str
    name: str = ""
    email_count: int = 0
    unsubscribe_links: set = field(default_factory=set)
    sample_subjects: list = field(default_factory=list)
    message_ids: list = field(default_factory=list)  # Store message IDs for batch operations

    def add_unsubscribe_link(self, link: str):
        """Add an unsubscribe link, keeping unique links only."""
        if link and link.startswith(('http://', 'https://', 'mailto:')):
            self.unsubscribe_links.add(link)

    @property
    def best_unsubscribe_link(self) -> Optional[str]:
        """Get the best unsubscribe link (prefer https over mailto)."""
        https_links = [l for l in self.unsubscribe_links if l.startswith('https://')]
        if https_links:
            return https_links[0]
        http_links = [l for l in self.unsubscribe_links if l.startswith('http://')]
        if http_links:
            return http_links[0]
        mailto_links = [l for l in self.unsubscribe_links if l.startswith('mailto:')]
        if mailto_links:
            return mailto_links[0]
        return None


class EmailAnalyzer:
    """Analyzes emails to identify marketing messages."""

    # Common marketing sender patterns
    MARKETING_PATTERNS = [
        r'newsletter@',
        r'marketing@',
        r'noreply@',
        r'no-reply@',
        r'donotreply@',
        r'news@',
        r'promo@',
        r'deals@',
        r'offers@',
        r'updates@',
        r'notify@',
        r'notifications@',
        r'info@',
        r'hello@',
        r'team@',
        r'support@',  # Often marketing in disguise
    ]

    def __init__(self, gmail_client):
        self.gmail_client = gmail_client
        self.senders: dict[str, MarketingSender] = {}

    def analyze_emails(self, messages: list[dict], progress_callback=None) -> dict[str, MarketingSender]:
        """
        Analyze a list of messages to extract marketing sender info.
        Uses batch requests for ~10x faster processing.

        Args:
            messages: List of message stubs from Gmail API
            progress_callback: Optional callback(current, total) for progress

        Returns:
            Dictionary mapping sender email to MarketingSender objects
        """
        self.senders = {}

        # Extract message IDs
        message_ids = [msg['id'] for msg in messages]

        # Batch fetch all messages (100 at a time)
        fetched_messages = self.gmail_client.batch_get_messages(
            message_ids,
            progress_callback=progress_callback
        )

        # Process each message
        for msg in fetched_messages:
            try:
                self._process_message(msg)
            except Exception:
                continue

        return self.senders

    def _process_message(self, msg: dict):
        """Process a single message and update sender info."""
        headers = {h['name']: h['value'] for h in msg.get('payload', {}).get('headers', [])}
        msg_id = msg.get('id', '')

        from_header = headers.get('From', '')
        sender_email, sender_name = self._parse_from_header(from_header)

        if not sender_email:
            return

        # Get or create sender entry
        if sender_email not in self.senders:
            self.senders[sender_email] = MarketingSender(
                email=sender_email,
                name=sender_name
            )

        sender = self.senders[sender_email]
        sender.email_count += 1

        # Store message ID (keep first few for unsubscribe link extraction)
        if len(sender.message_ids) < 3:
            sender.message_ids.append(msg_id)

        # Add subject as sample
        subject = headers.get('Subject', '')
        if subject and len(sender.sample_subjects) < 3:
            sender.sample_subjects.append(subject)

        # Extract unsubscribe link from List-Unsubscribe header
        list_unsub = headers.get('List-Unsubscribe', '')
        if list_unsub:
            links = self._parse_list_unsubscribe(list_unsub)
            for link in links:
                sender.add_unsubscribe_link(link)

    def _parse_from_header(self, from_header: str) -> tuple[str, str]:
        """Parse From header into (email, name) tuple."""
        # Format: "Name <email@example.com>" or just "email@example.com"
        match = re.match(r'^(?:"?([^"<]*)"?\s*)?<?([^<>\s]+@[^<>\s]+)>?', from_header.strip())
        if match:
            name = (match.group(1) or '').strip()
            email = match.group(2).lower().strip()
            return email, name
        return '', ''

    def _parse_list_unsubscribe(self, header: str) -> list[str]:
        """Parse List-Unsubscribe header for links."""
        links = []
        # Format: <http://...>, <mailto:...>
        matches = re.findall(r'<([^>]+)>', header)
        for match in matches:
            if match.startswith(('http://', 'https://', 'mailto:')):
                links.append(match)
        return links

    def extract_unsubscribe_from_body(self, message_id: str) -> Optional[str]:
        """
        Extract unsubscribe link from email body HTML.
        Use this as fallback when List-Unsubscribe header is missing.
        """
        body = self.gmail_client.get_message_body(message_id)
        if not body:
            return None

        soup = BeautifulSoup(body, 'html.parser')

        # Look for links with "unsubscribe" text
        for link in soup.find_all('a', href=True):
            link_text = link.get_text().lower()
            href = link['href']

            if 'unsubscribe' in link_text or 'opt out' in link_text or 'opt-out' in link_text:
                if href.startswith(('http://', 'https://')):
                    return href

        # Look for links containing "unsubscribe" in URL
        for link in soup.find_all('a', href=True):
            href = link['href']
            if 'unsubscribe' in href.lower() and href.startswith(('http://', 'https://')):
                return href

        return None

    def enrich_missing_unsubscribe_links(self, messages: list[dict], progress_callback=None):
        """
        For senders without unsubscribe links, try to extract from email body.
        This is slower as it requires fetching full message content.
        """
        # Get senders without links that have stored message IDs
        senders_to_check = [
            sender for sender in self.senders.values()
            if not sender.unsubscribe_links and sender.message_ids
        ]

        if not senders_to_check:
            return

        total = len(senders_to_check)
        for i, sender in enumerate(senders_to_check):
            if progress_callback:
                progress_callback(i + 1, total)

            # Try to extract unsubscribe link from the first available message
            for msg_id in sender.message_ids:
                try:
                    link = self.extract_unsubscribe_from_body(msg_id)
                    if link:
                        sender.add_unsubscribe_link(link)
                        break  # Found a link, no need to check more messages
                except:
                    continue

    def is_likely_marketing(self, sender_email: str) -> bool:
        """Check if sender email matches common marketing patterns."""
        for pattern in self.MARKETING_PATTERNS:
            if re.search(pattern, sender_email, re.IGNORECASE):
                return True
        return False

    def get_sorted_senders(self, min_emails: int = 1) -> list[MarketingSender]:
        """Get senders sorted by email count, descending."""
        filtered = [s for s in self.senders.values() if s.email_count >= min_emails]
        return sorted(filtered, key=lambda s: s.email_count, reverse=True)
