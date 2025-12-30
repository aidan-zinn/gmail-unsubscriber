#!/usr/bin/env python3
"""Gmail Marketing Email Scanner - Find and unsubscribe from marketing emails."""

import argparse
import sys
import time
import webbrowser
from pathlib import Path

from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn
from rich.table import Table
from rich.prompt import Prompt, Confirm
from rich.panel import Panel

from gmail_client import GmailClient
from email_analyzer import EmailAnalyzer, MarketingSender

console = Console()


def parse_args():
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Gmail Marketing Email Scanner - Find and unsubscribe from marketing emails"
    )
    parser.add_argument(
        '--mode', '-m',
        choices=['both', 'unsubscribe', 'delete'],
        default='both',
        help="Operation mode: 'both' (default), 'unsubscribe' only, or 'delete' only"
    )
    parser.add_argument(
        '--days', '-d',
        type=int,
        default=365,
        help="How many days back to search for emails (default: 365)"
    )
    return parser.parse_args()


def display_banner():
    """Display application banner."""
    console.print(Panel.fit(
        "[bold blue]Gmail Marketing Email Scanner[/bold blue]\n"
        "[dim]Find and unsubscribe from marketing emails[/dim]",
        border_style="blue"
    ))
    console.print()


def check_credentials():
    """Check if credentials.json exists."""
    if not Path('credentials.json').exists():
        console.print("[bold red]Error:[/bold red] credentials.json not found!")
        console.print()
        console.print("To use this tool, you need to set up Gmail API credentials:")
        console.print("1. Go to https://console.cloud.google.com/")
        console.print("2. Create a new project (or select existing)")
        console.print("3. Enable the Gmail API")
        console.print("4. Go to Credentials > Create Credentials > OAuth Client ID")
        console.print("5. Select 'Desktop application' as the type")
        console.print("6. Download the JSON file and save it as 'credentials.json' in this folder")
        console.print()
        console.print("See README.md for detailed instructions.")
        return False
    return True


def scan_emails(gmail_client: GmailClient, days_back: int = 365) -> list[dict]:
    """Scan Gmail for marketing emails."""
    query = gmail_client.get_marketing_emails_query(days_back=days_back)

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        transient=True,
    ) as progress:
        progress.add_task("Searching for marketing emails...", total=None)
        messages = gmail_client.search_emails(query, max_results=10000)

    console.print(f"[green]Found {len(messages)} potential marketing emails[/green]")
    return messages


def analyze_messages(analyzer: EmailAnalyzer, messages: list[dict]) -> dict[str, MarketingSender]:
    """Analyze messages and extract sender information."""
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
    ) as progress:
        task = progress.add_task("Analyzing emails...", total=len(messages))

        def update_progress(current, total):
            progress.update(task, completed=current)

        senders = analyzer.analyze_emails(messages, progress_callback=update_progress)

    return senders


def enrich_unsubscribe_links(analyzer: EmailAnalyzer, messages: list[dict]):
    """Try to find unsubscribe links for senders missing them."""
    senders_without_links = sum(1 for s in analyzer.senders.values() if not s.unsubscribe_links)

    if senders_without_links == 0:
        return

    console.print(f"[yellow]Looking for unsubscribe links in email bodies ({senders_without_links} senders)...[/yellow]")

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
    ) as progress:
        task = progress.add_task("Scanning email bodies...", total=senders_without_links)

        def update_progress(current, total):
            progress.update(task, completed=current)

        analyzer.enrich_missing_unsubscribe_links(messages, progress_callback=update_progress)


def display_senders(senders: list[MarketingSender], days: int = 365):
    """Display marketing senders in a table."""
    if days >= 365:
        period = f"Past {days // 365} Year{'s' if days >= 730 else ''}"
    elif days >= 30:
        period = f"Past {days // 30} Month{'s' if days >= 60 else ''}"
    else:
        period = f"Past {days} Day{'s' if days != 1 else ''}"
    table = Table(title=f"Marketing Email Senders ({period})")

    table.add_column("#", style="dim", width=4)
    table.add_column("Sender", style="cyan", no_wrap=True)
    table.add_column("Emails", justify="right", style="magenta")
    table.add_column("Unsubscribe", justify="center")
    table.add_column("Sample Subject", style="dim", max_width=40)

    for i, sender in enumerate(senders, 1):
        has_link = "[green]Yes[/green]" if sender.best_unsubscribe_link else "[red]No[/red]"
        display_name = sender.name if sender.name else sender.email
        if len(display_name) > 35:
            display_name = display_name[:32] + "..."

        sample = sender.sample_subjects[0] if sender.sample_subjects else ""
        if len(sample) > 40:
            sample = sample[:37] + "..."

        table.add_row(
            str(i),
            display_name,
            str(sender.email_count),
            has_link,
            sample
        )

    console.print(table)
    console.print()


def select_senders_to_unsubscribe(senders: list[MarketingSender]) -> list[MarketingSender]:
    """Interactive selection of senders to unsubscribe from."""
    console.print("[bold]Select senders to unsubscribe from:[/bold]")
    console.print("[dim]Enter numbers separated by commas (e.g., 1,3,5-10), 'all', or 'none'[/dim]")
    console.print()

    selection = Prompt.ask("Selection")

    if selection.lower() == 'none':
        return []

    if selection.lower() == 'all':
        return [s for s in senders if s.best_unsubscribe_link]

    # Parse selection (supports ranges like 1-5)
    selected_indices = set()
    parts = selection.replace(' ', '').split(',')

    for part in parts:
        if '-' in part:
            try:
                start, end = part.split('-')
                selected_indices.update(range(int(start), int(end) + 1))
            except ValueError:
                continue
        else:
            try:
                selected_indices.add(int(part))
            except ValueError:
                continue

    selected = []
    for i in selected_indices:
        if 1 <= i <= len(senders):
            sender = senders[i - 1]
            if sender.best_unsubscribe_link:
                selected.append(sender)
            else:
                console.print(f"[yellow]Skipping {sender.email} - no unsubscribe link found[/yellow]")

    return selected


def unsubscribe(senders: list[MarketingSender]) -> list[MarketingSender]:
    """Open unsubscribe links in browser. Returns list of completed senders."""
    if not senders:
        console.print("[yellow]No senders selected for unsubscribe.[/yellow]")
        return []

    console.print(f"\n[bold]Opening {len(senders)} unsubscribe links in your browser...[/bold]")
    console.print("[dim]Complete each unsubscribe page in your browser.[/dim]\n")

    completed = []
    for sender in senders:
        link = sender.best_unsubscribe_link
        if link.startswith('mailto:'):
            console.print(f"[yellow]Mailto link for {sender.email}: {link}[/yellow]")
            console.print("[dim]  (Open this in your email client to unsubscribe)[/dim]")
            completed.append(sender)
        else:
            console.print(f"[green]Opening:[/green] {sender.name or sender.email}")
            webbrowser.open(link)
            completed.append(sender)

            # Ask before opening next to avoid overwhelming
            if sender != senders[-1]:
                if not Confirm.ask("Open next unsubscribe link?", default=True):
                    remaining = len(senders) - senders.index(sender) - 1
                    console.print(f"[yellow]Stopped. {remaining} links remaining.[/yellow]")
                    break

    console.print("\n[bold green]Unsubscribe complete![/bold green]")
    return completed


def select_senders_to_delete(senders: list[MarketingSender], all_senders: list[MarketingSender]) -> list[MarketingSender]:
    """Interactive selection of senders whose emails to delete."""
    console.print("\n[bold]Select senders whose emails you want to DELETE:[/bold]")
    console.print("[dim]Enter numbers separated by commas (e.g., 1,3,5-10), 'all', or 'none'[/dim]")
    console.print("[dim]Note: Emails will be moved to Trash (recoverable for 30 days)[/dim]")
    console.print()

    # Show the senders that were unsubscribed from
    table = Table(title="Senders You Unsubscribed From")
    table.add_column("#", style="dim", width=4)
    table.add_column("Sender", style="cyan")
    table.add_column("Emails", justify="right", style="magenta")

    for i, sender in enumerate(senders, 1):
        display_name = sender.name if sender.name else sender.email
        table.add_row(str(i), display_name, str(sender.email_count))

    console.print(table)
    console.print()

    selection = Prompt.ask("Selection")

    if selection.lower() == 'none':
        return []

    if selection.lower() == 'all':
        return list(senders)

    # Parse selection
    selected_indices = set()
    parts = selection.replace(' ', '').split(',')

    for part in parts:
        if '-' in part:
            try:
                start, end = part.split('-')
                selected_indices.update(range(int(start), int(end) + 1))
            except ValueError:
                continue
        else:
            try:
                selected_indices.add(int(part))
            except ValueError:
                continue

    selected = []
    for i in selected_indices:
        if 1 <= i <= len(senders):
            selected.append(senders[i - 1])

    return selected


def retry_with_backoff(func, max_retries=5):
    """Retry a function with exponential backoff on rate limit errors."""
    from googleapiclient.errors import HttpError

    for attempt in range(max_retries):
        try:
            return func()
        except HttpError as e:
            if e.resp.status == 403 and 'rateLimitExceeded' in str(e):
                wait_time = (2 ** attempt) + 1  # 2, 3, 5, 9, 17 seconds
                console.print(f"[yellow]Rate limited. Waiting {wait_time}s...[/yellow]")
                time.sleep(wait_time)
            else:
                raise
    # Final attempt
    return func()


def delete_emails(gmail_client: GmailClient, senders: list[MarketingSender]):
    """Delete all emails from selected senders."""
    if not senders:
        console.print("[yellow]No senders selected for deletion.[/yellow]")
        return

    total_emails = sum(s.email_count for s in senders)
    console.print(f"\n[bold red]About to delete ~{total_emails} emails from {len(senders)} senders[/bold red]")

    if not Confirm.ask("Are you sure you want to proceed?", default=False):
        console.print("[yellow]Deletion cancelled.[/yellow]")
        return

    total_deleted = 0

    for i, sender in enumerate(senders):
        console.print(f"\n[bold]Deleting emails from {sender.name or sender.email}... ({i+1}/{len(senders)})[/bold]")

        # Find all emails from this sender (with retry)
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            transient=True,
        ) as progress:
            progress.add_task(f"Searching for emails from {sender.email}...", total=None)
            messages = retry_with_backoff(
                lambda: gmail_client.search_emails_from_sender(sender.email)
            )

        if not messages:
            console.print(f"[dim]No emails found from {sender.email}[/dim]")
            continue

        console.print(f"[dim]Found {len(messages)} emails[/dim]")

        # Delete them
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
        ) as progress:
            task = progress.add_task("Moving to trash...", total=len(messages))

            def update_progress(current, total):
                progress.update(task, completed=current)

            message_ids = [m['id'] for m in messages]
            deleted = gmail_client.batch_trash_messages(message_ids, progress_callback=update_progress)

        console.print(f"[green]Deleted {deleted} emails from {sender.name or sender.email}[/green]")
        total_deleted += deleted

        # Small delay between senders to avoid rate limits
        if i < len(senders) - 1:
            time.sleep(0.5)

    console.print(f"\n[bold green]Done! Moved {total_deleted} emails to Trash.[/bold green]")
    console.print("[dim]Emails will be permanently deleted after 30 days, or you can empty Trash manually.[/dim]")

    # Show remaining email count
    remaining = gmail_client.get_email_count()
    console.print(f"\n[cyan]Total emails remaining in mailbox: {remaining:,}[/cyan]")


def select_senders_for_deletion(senders: list[MarketingSender]) -> list[MarketingSender]:
    """Interactive selection of senders whose emails to delete (from full list)."""
    console.print("[bold]Select senders whose emails you want to DELETE:[/bold]")
    console.print("[dim]Enter numbers separated by commas (e.g., 1,3,5-10), 'all', or 'none'[/dim]")
    console.print("[dim]Note: Emails will be moved to Trash (recoverable for 30 days)[/dim]")
    console.print()

    selection = Prompt.ask("Selection")

    if selection.lower() == 'none':
        return []

    if selection.lower() == 'all':
        return list(senders)

    # Parse selection
    selected_indices = set()
    parts = selection.replace(' ', '').split(',')

    for part in parts:
        if '-' in part:
            try:
                start, end = part.split('-')
                selected_indices.update(range(int(start), int(end) + 1))
            except ValueError:
                continue
        else:
            try:
                selected_indices.add(int(part))
            except ValueError:
                continue

    selected = []
    for i in selected_indices:
        if 1 <= i <= len(senders):
            selected.append(senders[i - 1])

    return selected


def main():
    """Main entry point."""
    args = parse_args()
    mode = args.mode
    days = args.days

    display_banner()

    # Show current settings
    mode_labels = {'both': 'Unsubscribe + Delete', 'unsubscribe': 'Unsubscribe Only', 'delete': 'Delete Only'}
    console.print(f"[dim]Mode: {mode_labels[mode]} | Searching past {days} days[/dim]\n")

    if not check_credentials():
        sys.exit(1)

    # Authenticate and create client
    console.print("[bold]Connecting to Gmail...[/bold]")
    try:
        gmail_client = GmailClient()
    except Exception as e:
        console.print(f"[bold red]Authentication failed:[/bold red] {e}")
        sys.exit(1)

    console.print("[green]Connected![/green]\n")

    # Scan for marketing emails
    messages = scan_emails(gmail_client, days_back=days)

    if not messages:
        console.print(f"[yellow]No marketing emails found in the past {days} days.[/yellow]")
        sys.exit(0)

    # Analyze messages
    analyzer = EmailAnalyzer(gmail_client)
    analyze_messages(analyzer, messages)

    # Try to find unsubscribe links from email bodies (only relevant for unsubscribe modes)
    if mode in ('both', 'unsubscribe'):
        if Confirm.ask("Search email bodies for additional unsubscribe links? (slower)", default=False):
            enrich_unsubscribe_links(analyzer, messages)

    # Get sorted senders
    senders = analyzer.get_sorted_senders(min_emails=1)

    if not senders:
        console.print("[yellow]No marketing senders identified.[/yellow]")
        sys.exit(0)

    console.print(f"\n[bold]Found {len(senders)} unique marketing senders[/bold]\n")

    # Display senders
    display_senders(senders, days=days)

    if mode == 'unsubscribe':
        # Unsubscribe only
        selected = select_senders_to_unsubscribe(senders)
        unsubscribe(selected)

    elif mode == 'delete':
        # Delete only
        to_delete = select_senders_for_deletion(senders)
        delete_emails(gmail_client, to_delete)

    else:  # mode == 'both'
        # Unsubscribe first
        selected = select_senders_to_unsubscribe(senders)
        unsubscribed = unsubscribe(selected)

        # Offer to delete emails from unsubscribed senders
        if unsubscribed:
            console.print()
            if Confirm.ask("Would you like to delete emails from the senders you unsubscribed from?", default=True):
                to_delete = select_senders_to_delete(unsubscribed, senders)
                delete_emails(gmail_client, to_delete)

    console.print("\n[bold]All done![/bold]")


if __name__ == '__main__':
    main()
