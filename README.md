# Gmail Marketing Email Scanner

A Python CLI tool that scans your Gmail for marketing emails from the past year and helps you unsubscribe.

## Setup

### 1. Install Dependencies

```bash
cd gmail-unsubscriber
pip install -r requirements.txt
```

### 2. Set Up Gmail API Credentials

You need to create OAuth credentials to allow the script to read your emails.

1. Go to [Google Cloud Console](https://console.cloud.google.com/)

2. Create a new project (or select an existing one)
   - Click the project dropdown at the top
   - Click "New Project"
   - Name it something like "Gmail Unsubscriber"

3. Enable the Gmail API
   - Go to "APIs & Services" > "Library"
   - Search for "Gmail API"
   - Click "Enable"

4. Configure OAuth Consent Screen
   - Go to "APIs & Services" > "OAuth consent screen"
   - Select "External" (unless you have a Google Workspace account)
   - Fill in required fields (app name, user support email, developer email)
   - Click "Save and Continue"
   - On Scopes page, click "Add or Remove Scopes"
   - Find and select `https://www.googleapis.com/auth/gmail.readonly`
   - Click "Save and Continue"
   - Add your email as a test user
   - Click "Save and Continue"

5. Create OAuth Credentials
   - Go to "APIs & Services" > "Credentials"
   - Click "Create Credentials" > "OAuth client ID"
   - Select "Desktop application" as the type
   - Name it (e.g., "Gmail Unsubscriber Desktop")
   - Click "Create"

6. Download the credentials
   - Click the download button (JSON) next to your new credential
   - Save the file as `credentials.json` in the `gmail-unsubscriber` folder

## Usage

```bash
python main.py
```

On first run:
1. A browser window will open for Google OAuth consent
2. Sign in and grant read-only access to your Gmail
3. The script will scan your emails and show marketing senders
4. Select which senders to unsubscribe from
5. Unsubscribe links open in your browser

## How It Works

The tool identifies marketing emails by:
- Gmail's "Promotions" category
- `List-Unsubscribe` headers (RFC 2369 standard)
- Emails containing "unsubscribe" text

It groups emails by sender and extracts unsubscribe links from headers and email bodies.

## Security

- **Read-only access**: The script only reads emails, never modifies or deletes
- **Local credentials**: Your token stays on your machine
- **No password storage**: Uses OAuth (Google's secure authentication)
- **Revoke anytime**: Go to https://myaccount.google.com/permissions to remove access

## Files

- `main.py` - Interactive CLI interface
- `gmail_client.py` - Gmail API authentication and email fetching
- `email_analyzer.py` - Marketing email detection logic
- `credentials.json` - Your OAuth credentials (you create this)
- `token.json` - Cached auth token (created on first run)
