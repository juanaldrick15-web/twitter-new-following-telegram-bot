import os
import json
import csv
import requests
from pathlib import Path
from datetime import datetime

from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
)

# ===============================
# CONFIG
# ===============================

# Get secrets from environment variables (Railway will set these)
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
API_KEY = os.getenv("TWITTER_API_IO_KEY")  # twitterapi.io key

BASE_URL = "https://api.twitterapi.io"

# Data directories / files
SEEN_DIR = Path("seen_following")
SEEN_DIR.mkdir(exist_ok=True)

EXCEL_FILE = Path("new_following_log.csv")


# ===============================
# TWITTER API HELPERS
# ===============================

def get_following(screen_name: str, page_size: int = 200):
    """
    Fetch the accounts that `screen_name` is following using twitterapi.io.

    Endpoint: GET https://api.twitterapi.io/twitter/user/followings
    Query params:
        - userName
        - pageSize
    """
    url = f"{BASE_URL}/twitter/user/followings"
    headers = {
        "X-API-Key": API_KEY
    }
    params = {
        "userName": screen_name,
        "pageSize": page_size,
    }

    resp = requests.get(url, headers=headers, params=params, timeout=15)
    if not resp.ok:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text}")

    data = resp.json()
    users = data.get("followings", [])

    following = []
    for u in users:
        handle = u.get("userName")
        name = u.get("name")
        if handle:
            following.append({
                "name": name or "",
                "handle": handle,
            })
    return following


def load_seen(handle: str):
    handle = handle.lower()
    path = SEEN_DIR / f"{handle}.json"
    if not path.exists():
        return set()
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    return set(data)


def save_seen(handle: str, handles_set):
    handle = handle.lower()
    path = SEEN_DIR / f"{handle}.json"
    with path.open("w", encoding="utf-8") as f:
        json.dump(sorted(list(handles_set)), f, ensure_ascii=False, indent=2)


def append_to_excel(new_accounts, tracked_handle: str):
    file_exists = EXCEL_FILE.exists()
    with EXCEL_FILE.open("a", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(["timestamp", "tracked_user", "name", "handle"])

        ts = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
        for acc in new_accounts:
            writer.writerow([ts, f"@{tracked_handle}", acc["name"], f"@{acc['handle']}"])


def get_new_follows(handle: str):
    seen = load_seen(handle)
    current_following = get_following(handle)

    current_handles = {u["handle"] for u in current_following}
    new_handles = current_handles - seen

    new_accounts = [u for u in current_following if u["handle"] in new_handles]

    updated_seen = seen | current_handles
    save_seen(handle, updated_seen)

    if new_accounts:
        append_to_excel(new_accounts, handle)

    return new_accounts


# ===============================
# TELEGRAM HANDLERS
# ===============================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "👋 Hi! I'm a Twitter follow-tracker bot.\n\n"
        "Commands:\n"
        "  /track <handle>  – start tracking a handle\n\n"
        "Examples:\n"
        "  /track elonmusk\n"
        "  /track @binance\n"
        "I'll check that handle periodically and DM you when it follows new accounts."
    )
    await update.message.reply_text(text)


async def track(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Please provide a handle. Example:\n/track elonmusk")
        return

    raw = context.args[0].strip()
    handle = raw.lstrip("@")

    if not handle:
        await update.message.reply_text("Handle cannot be empty. Try again like:\n/track elonmusk")
        return

    chat_id = update.effective_chat.id
    job_name = f"{chat_id}_{handle.lower()}"

    existing = context.job_queue.get_jobs_by_name(job_name)
    if existing:
        await update.message.reply_text(f"Already tracking @{handle} in this chat.")
        return

    # Run immediately and then every 5 minutes (300s)
    context.job_queue.run_repeating(
        check_handle_job,
        interval=300,
        first=0,
        name=job_name,
        data={"chat_id": chat_id, "handle": handle},
    )

    await update.message.reply_text(
        f"✅ Now tracking @{handle}.\n"
        f"I'll notify you here whenever @{handle} follows new accounts."
    )


async def check_handle_job(context: ContextTypes.DEFAULT_TYPE):
    job = context.job
    chat_id = job.data["chat_id"]
    handle = job.data["handle"]

    try:
        new_accounts = get_new_follows(handle)
    except Exception as e:
        # You can hide this in production if it's too noisy
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"⚠️ Error while checking @{handle}: {e}"
        )
        return

    if not new_accounts:
        return

    lines = [f"📈 New accounts followed by @{handle}:"]
    for acc in new_accounts:
        lines.append(f"- {acc['name']} (@{acc['handle']})")

    await context.bot.send_message(chat_id=chat_id, text="\n".join(lines))


# ===============================
# MAIN
# ===============================

def main():
    if not TELEGRAM_BOT_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN env var is not set.")
    if not API_KEY:
        raise RuntimeError("TWITTER_API_IO_KEY env var is not set.")

    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("track", track))

    print("Bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
