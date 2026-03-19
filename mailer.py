import csv
import os
import random
import smtplib
import ssl
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Dict, List, Optional, Set
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465


@dataclass
class SMTPAccount:
    email: str
    app_password: str
    daily_limit: int
    enabled: bool = True
    sent_today: int = 0


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name, str(default)).strip()
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got '{raw}'") from exc


def env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def load_template(path: Path) -> str:
    if not path.exists():
        raise FileNotFoundError(f"Template not found: {path}")
    return path.read_text(encoding="utf-8").strip()


def load_templates(single_path: Path, directory_path: Path, label: str) -> List[str]:
    dir_templates: List[str] = []
    if directory_path.exists():
        for template_file in sorted(directory_path.glob("*.txt")):
            content = template_file.read_text(encoding="utf-8").strip()
            if content:
                dir_templates.append(content)
        if dir_templates:
            return dir_templates

    if single_path.exists():
        single_template = load_template(single_path)
        return [single_template]

    raise FileNotFoundError(
        f"No {label} templates found. Add {single_path.name} or one/more *.txt files in {directory_path}"
    )


def load_accounts(path: Path, default_daily_limit: int) -> List[SMTPAccount]:
    if not path.exists():
        raise FileNotFoundError(
            f"Accounts file not found: {path}. Copy accounts.example.csv to accounts.csv and fill it in."
        )

    accounts: List[SMTPAccount] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = set(reader.fieldnames or [])
        required = {"email", "app_password"}
        missing = required - columns
        if missing:
            raise ValueError(f"Accounts file is missing columns: {', '.join(sorted(missing))}")

        for idx, row in enumerate(reader, start=2):
            email = (row.get("email") or "").strip()
            app_password = (row.get("app_password") or "").strip()
            if not email or not app_password:
                continue

            enabled_raw = (row.get("enabled") or "true").strip().lower()
            enabled = enabled_raw in {"1", "true", "yes", "y", "on"}
            daily_limit_raw = (row.get("daily_limit") or "").strip()
            if daily_limit_raw:
                try:
                    daily_limit = int(daily_limit_raw)
                except ValueError as exc:
                    raise ValueError(
                        f"Invalid daily_limit '{daily_limit_raw}' at {path}:{idx}"
                    ) from exc
            else:
                daily_limit = default_daily_limit

            accounts.append(
                SMTPAccount(
                    email=email,
                    app_password=app_password,
                    daily_limit=daily_limit,
                    enabled=enabled,
                )
            )

    active_accounts = [a for a in accounts if a.enabled]
    if not active_accounts:
        raise ValueError("No enabled accounts found in accounts.csv")
    return active_accounts


def load_leads(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"Leads file not found: {path}")

    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("Leads CSV has no header row")
        leads = []
        for row in reader:
            normalized = {k.strip(): (v or "").strip() for k, v in row.items() if k}
            leads.append(normalized)
        return leads


def load_suppression(path: Path) -> Set[str]:
    if not path.exists():
        return set()

    suppressed: Set[str] = set()
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames and "email" in reader.fieldnames:
            for row in reader:
                email = (row.get("email") or "").strip().lower()
                if email:
                    suppressed.add(email)
        else:
            handle.seek(0)
            raw_reader = csv.reader(handle)
            for row in raw_reader:
                if not row:
                    continue
                email = (row[0] or "").strip().lower()
                if email and "@" in email:
                    suppressed.add(email)
    return suppressed


def ensure_log_exists(path: Path) -> None:
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["timestamp_utc", "campaign_id", "lead_email", "account_email", "status", "detail"]
        )


def append_log(
    path: Path,
    campaign_id: str,
    lead_email: str,
    account_email: str,
    status: str,
    detail: str,
) -> None:
    ensure_log_exists(path)
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                datetime.now(timezone.utc).isoformat(),
                campaign_id,
                lead_email,
                account_email,
                status,
                detail,
            ]
        )


def load_already_sent(path: Path, dedupe_across_campaigns: bool, campaign_id: str) -> Set[str]:
    if not path.exists():
        return set()
    sent: Set[str] = set()
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            status = (row.get("status") or "").strip().lower()
            if status != "sent":
                continue
            row_campaign = (row.get("campaign_id") or "").strip()
            if not dedupe_across_campaigns and row_campaign != campaign_id:
                continue
            email = (row.get("lead_email") or "").strip().lower()
            if email:
                sent.add(email)
    return sent


def load_daily_account_sent_counts(
    path: Path,
    target_day,
    timezone_name: str,
) -> Dict[str, int]:
    if not path.exists():
        return {}

    tz = ZoneInfo(timezone_name)
    sent_counts: Dict[str, int] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            status = (row.get("status") or "").strip().lower()
            if status != "sent":
                continue

            account_email = (row.get("account_email") or "").strip().lower()
            if not account_email:
                continue

            timestamp_raw = (row.get("timestamp_utc") or "").strip()
            if not timestamp_raw:
                continue

            try:
                timestamp = datetime.fromisoformat(timestamp_raw)
            except ValueError:
                continue

            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=timezone.utc)

            local_day = timestamp.astimezone(tz).date()
            if local_day != target_day:
                continue

            sent_counts[account_email] = sent_counts.get(account_email, 0) + 1

    return sent_counts


def render_template(template: str, lead: Dict[str, str]) -> str:
    try:
        return template.format_map(lead)
    except KeyError as exc:
        key = str(exc).strip("'")
        available = ", ".join(sorted(lead.keys()))
        raise KeyError(
            f"Missing placeholder '{key}' in lead row. Available columns: {available}"
        ) from exc


def choose_template(templates: List[str], sent_count: int, mode: str) -> str:
    if not templates:
        raise ValueError("Template list cannot be empty")
    if mode == "random":
        return random.choice(templates)
    return templates[sent_count % len(templates)]


def next_available_account_index(accounts: List[SMTPAccount], start_index: int) -> Optional[int]:
    count = len(accounts)
    for offset in range(count):
        idx = (start_index + offset) % count
        acct = accounts[idx]
        if acct.enabled and acct.sent_today < acct.daily_limit:
            return idx
    return None


def send_email(
    account: SMTPAccount,
    to_email: str,
    subject: str,
    body: str,
    from_name: str,
    reply_to: str,
) -> None:
    msg = EmailMessage()
    if from_name:
        msg["From"] = f"{from_name} <{account.email}>"
    else:
        msg["From"] = account.email
    msg["To"] = to_email
    msg["Subject"] = subject
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(body)

    context = ssl.create_default_context()
    with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=context, timeout=60) as server:
        server.login(account.email, account.app_password)
        server.send_message(msg)


def main() -> int:
    load_dotenv()

    project_root = Path(__file__).resolve().parent
    leads_csv = Path(os.getenv("LEADS_CSV", str(project_root / "leads.csv"))).expanduser()
    accounts_csv = Path(os.getenv("ACCOUNTS_CSV", str(project_root / "accounts.csv"))).expanduser()
    suppression_csv = Path(
        os.getenv("SUPPRESSION_CSV", str(project_root / "suppression.csv"))
    ).expanduser()
    subject_template_path = Path(
        os.getenv("SUBJECT_TEMPLATE_PATH", str(project_root / "templates" / "subject.txt"))
    ).expanduser()
    body_template_path = Path(
        os.getenv("BODY_TEMPLATE_PATH", str(project_root / "templates" / "body.txt"))
    ).expanduser()
    subject_templates_dir = Path(
        os.getenv("SUBJECT_TEMPLATES_DIR", str(project_root / "templates" / "subjects"))
    ).expanduser()
    body_templates_dir = Path(
        os.getenv("BODY_TEMPLATES_DIR", str(project_root / "templates" / "bodies"))
    ).expanduser()
    sent_log_csv = Path(
        os.getenv("SENT_LOG_CSV", str(project_root / "state" / "sent_log.csv"))
    ).expanduser()

    campaign_id = os.getenv("CAMPAIGN_ID", datetime.now().strftime("campaign_%Y%m%d_%H%M%S")).strip()
    from_name = os.getenv("FROM_NAME", "").strip()
    reply_to = os.getenv("REPLY_TO", "").strip()

    default_daily_limit = env_int("DEFAULT_DAILY_LIMIT_PER_ACCOUNT", 100)
    min_seconds_between_emails = env_int("MIN_SECONDS_BETWEEN_EMAILS", 10)
    min_seconds_before_account_switch = env_int("MIN_SECONDS_BEFORE_ACCOUNT_SWITCH", 25)
    max_emails_per_account_streak = env_int("MAX_EMAILS_PER_ACCOUNT_STREAK", 3)
    max_sends_this_run = env_int("MAX_SENDS_THIS_RUN", 0)
    start_row = env_int("START_ROW", 1)
    start_account_index_1_based = env_int("START_ACCOUNT_INDEX", 1)
    dry_run = env_bool("DRY_RUN", True)
    dedupe_across_campaigns = env_bool("DEDUPE_ACROSS_CAMPAIGNS", True)
    template_selection_mode = os.getenv("TEMPLATE_SELECTION", "round_robin").strip().lower()
    random_seed = os.getenv("RANDOM_SEED", "").strip()
    daily_limit_timezone = os.getenv("DAILY_LIMIT_TIMEZONE", "Asia/Calcutta").strip() or "UTC"

    if template_selection_mode not in {"round_robin", "random"}:
        raise ValueError("TEMPLATE_SELECTION must be 'round_robin' or 'random'")
    if random_seed:
        random.seed(random_seed)

    if start_row < 1:
        raise ValueError("START_ROW must be >= 1")

    accounts = load_accounts(accounts_csv, default_daily_limit)
    if start_account_index_1_based < 1 or start_account_index_1_based > len(accounts):
        raise ValueError(
            f"START_ACCOUNT_INDEX must be between 1 and {len(accounts)}"
        )

    leads = load_leads(leads_csv)
    suppression = load_suppression(suppression_csv)
    already_sent = load_already_sent(sent_log_csv, dedupe_across_campaigns, campaign_id)
    today_in_limit_timezone = datetime.now(ZoneInfo(daily_limit_timezone)).date()
    sent_today_by_account = load_daily_account_sent_counts(
        sent_log_csv,
        target_day=today_in_limit_timezone,
        timezone_name=daily_limit_timezone,
    )
    for account in accounts:
        account.sent_today = sent_today_by_account.get(account.email.lower(), 0)
    subject_templates = load_templates(subject_template_path, subject_templates_dir, "subject")
    body_templates = load_templates(body_template_path, body_templates_dir, "body")

    print(f"Campaign ID: {campaign_id}")
    print(f"Dry run: {dry_run}")
    print(f"Loaded leads: {len(leads)}")
    print(f"Loaded accounts: {len(accounts)}")
    print(f"Suppressed emails: {len(suppression)}")
    print(f"Already sent dedupe set: {len(already_sent)}")
    print(f"Subject templates loaded: {len(subject_templates)}")
    print(f"Body templates loaded: {len(body_templates)}")
    print(f"Template selection mode: {template_selection_mode}")
    print(f"Daily limit timezone: {daily_limit_timezone}")
    print(f"Daily limit day: {today_in_limit_timezone.isoformat()}")

    # START_ROW is 1-based and includes header in external tools, but here we apply it to data rows.
    row_start_index = start_row - 1
    if row_start_index >= len(leads):
        print("START_ROW is beyond the number of leads. Nothing to send.")
        return 0

    start_index_zero_based = start_account_index_1_based - 1
    current_account_index = next_available_account_index(accounts, start_index_zero_based)
    if current_account_index is None:
        print("No account has capacity (daily_limit reached).")
        return 0

    emails_on_current_account = 0
    last_switch_monotonic = time.monotonic()
    last_send_monotonic: Optional[float] = None
    sent_count = 0
    skipped_count = 0
    failed_count = 0

    for lead in leads[row_start_index:]:
        email = (lead.get("email") or "").strip().lower()
        if not email or "@" not in email:
            skipped_count += 1
            append_log(sent_log_csv, campaign_id, email or "-", "-", "skipped_invalid_email", "")
            continue

        if email in suppression:
            skipped_count += 1
            append_log(sent_log_csv, campaign_id, email, "-", "skipped_suppressed", "")
            continue

        if email in already_sent:
            skipped_count += 1
            append_log(sent_log_csv, campaign_id, email, "-", "skipped_already_sent", "")
            continue

        now = time.monotonic()
        should_switch = False
        if max_emails_per_account_streak > 0 and emails_on_current_account >= max_emails_per_account_streak:
            should_switch = True
        if (
            min_seconds_before_account_switch > 0
            and emails_on_current_account > 0
            and (now - last_switch_monotonic) >= min_seconds_before_account_switch
        ):
            should_switch = True
        if accounts[current_account_index].sent_today >= accounts[current_account_index].daily_limit:
            should_switch = True

        if should_switch:
            next_idx = next_available_account_index(accounts, current_account_index + 1)
            if next_idx is None:
                print("All accounts reached daily_limit. Stopping this run.")
                break
            current_account_index = next_idx
            emails_on_current_account = 0
            last_switch_monotonic = time.monotonic()

        account = accounts[current_account_index]

        if last_send_monotonic is not None and min_seconds_between_emails > 0:
            elapsed = time.monotonic() - last_send_monotonic
            if elapsed < min_seconds_between_emails:
                time.sleep(min_seconds_between_emails - elapsed)

        try:
            subject_template = choose_template(subject_templates, sent_count, template_selection_mode)
            body_template = choose_template(body_templates, sent_count, template_selection_mode)
            subject = render_template(subject_template, lead)
            body = render_template(body_template, lead)

            if dry_run:
                print(
                    f"[DRY RUN] account={account.email} to={email} subject={subject[:70]!r}"
                )
            else:
                send_email(
                    account=account,
                    to_email=email,
                    subject=subject,
                    body=body,
                    from_name=from_name,
                    reply_to=reply_to,
                )
                print(f"[SENT] account={account.email} to={email}")

            append_log(
                sent_log_csv,
                campaign_id,
                email,
                account.email,
                "sent" if not dry_run else "dry_run_sent",
                "",
            )
            account.sent_today += 1
            emails_on_current_account += 1
            already_sent.add(email)
            sent_count += 1
            last_send_monotonic = time.monotonic()

            if max_sends_this_run > 0 and sent_count >= max_sends_this_run:
                print(f"Reached MAX_SENDS_THIS_RUN={max_sends_this_run}. Stopping.")
                break
        except Exception as exc:
            failed_count += 1
            append_log(sent_log_csv, campaign_id, email, account.email, "failed", str(exc))
            print(f"[FAILED] account={account.email} to={email} error={exc}")

    print("")
    print("Run complete.")
    print(f"Sent: {sent_count}")
    print(f"Skipped: {skipped_count}")
    print(f"Failed: {failed_count}")
    print("Per-account usage:")
    for acct in accounts:
        print(f"  {acct.email}: {acct.sent_today}/{acct.daily_limit}")
    print(f"Log file: {sent_log_csv}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Fatal error: {exc}", file=sys.stderr)
        raise
