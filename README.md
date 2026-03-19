# Gmail Mail Merge (Multi-Account, Rate Limited)

This project sends personalized emails from a leads CSV using multiple Gmail accounts with:
- configurable delay between emails
- account rotation
- per-account daily limits
- dedupe and suppression checks
- dry-run mode by default

## 1. Setup

1. Install Python 3.10+.
2. Open terminal in `C:\CODE\gmail_mail_merge`.
3. Install dependencies:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

4. Copy config templates:

```powershell
Copy-Item .env.example .env
Copy-Item accounts.example.csv accounts.csv
```

5. Fill `accounts.csv` with Gmail addresses + app passwords.
6. Update `.env` paths and limits as needed.
7. Edit templates:
- `templates/subject.txt`
- `templates/body.txt`
- or add many files in:
- `templates/subjects/*.txt`
- `templates/bodies/*.txt`

## 2. Your Current Leads File

Your CSV at `C:\CODE\geo_real_estate_leads\real_estate_leads.csv` is already wired in `.env.example`.
Detected columns:
- `name`
- `brokerage`
- `city`
- `website`
- `email`

Use placeholders like `{name}`, `{brokerage}`, `{city}`, `{website}`, `{email}` in templates.

## 2.1 Single vs Multiple Templates

- Single template mode (default): fill `templates/subject.txt` and `templates/body.txt`.
- Multi-template mode: add one or more `.txt` files in:
  - `templates/subjects/`
  - `templates/bodies/`
- If folder templates exist, they are used automatically.
- Rotation strategy is controlled by:
  - `TEMPLATE_SELECTION=round_robin` (default)
  - `TEMPLATE_SELECTION=random`

## 3. Safe First Run (Dry Run)

Keep `DRY_RUN=true` and run:

```powershell
python mailer.py
```

It will not send emails; it only validates and logs output.

## 4. Real Sending

1. Set `DRY_RUN=false` in `.env`.
2. Run:

```powershell
python mailer.py
```

## 5. Key Controls

- `MIN_SECONDS_BETWEEN_EMAILS=10`
- `MIN_SECONDS_BEFORE_ACCOUNT_SWITCH=25`
- `MAX_EMAILS_PER_ACCOUNT_STREAK=3`
- `DEFAULT_DAILY_LIMIT_PER_ACCOUNT=100`
- `MAX_SENDS_THIS_RUN=0` (`0` means no run cap)
- `START_ACCOUNT_INDEX=1` (1-based index in `accounts.csv`)
- `DAILY_LIMIT_TIMEZONE=Asia/Calcutta` (true per-day counting from `sent_log.csv`)
- `TEMPLATE_SELECTION=round_robin` or `random`

## 6. Files

- `mailer.py` main script
- `.env` runtime config
- `accounts.csv` account credentials (local only)
- `suppression.csv` emails to never send
- `state/sent_log.csv` run history and errors

## 7. Notes

- Gmail SMTP uses `smtp.gmail.com:465`.
- App passwords require Google 2-Step Verification.
- Do not commit `.env`, `accounts.csv`, or `state/sent_log.csv`.
