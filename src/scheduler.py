"""Job scheduling — multi-user portal checks, reminders, cleanup.

For each registered user:
- Monday 7:00 AM: Full week overview
- Daily first check: Today's schedule (if classes)
- Every check (4x/day): Detect changes, check grades/exams
- 30 min before class: Reminder (auto-deleted after)
"""

import hashlib
import json
import logging
from dataclasses import asdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from telegram.ext import ContextTypes

from src import database as db
from src import notifier
from src.config import (
    CHECK_TIMES,
    EPU_PORTAL_URL,
    REMINDER_MINUTES_BEFORE,
    TIMEZONE,
)
from src.scraper import EPUPortalScraper, hash_entries

logger = logging.getLogger(__name__)
tz = ZoneInfo(TIMEZONE)

# EPU official period-to-time mapping
_PERIOD_TIMES = {
    1:  ("07:00", "07:50"),   2: ("07:55", "08:45"),
    3:  ("08:50", "09:40"),   4: ("09:50", "10:40"),
    5:  ("10:45", "11:35"),   6: ("12:30", "13:20"),
    7:  ("13:25", "14:15"),   8: ("14:20", "15:10"),
    9:  ("15:20", "16:10"),  10: ("16:15", "17:05"),
    11: ("17:30", "18:20"),  12: ("18:25", "19:15"),
    13: ("19:20", "20:10"),  14: ("20:15", "21:05"),
}


async def check_all_users(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Run portal check for every approved user."""
    users = db.get_approved_users()
    if not users:
        logger.info("No approved users, skipping check")
        return

    for user in users:
        try:
            await _check_user(user, context)
        except Exception as e:
            logger.error("Check failed for user %s: %s", user["student_id"], e)
            db.log_check("portal", "error", str(e), user["id"])


async def _check_user(user: dict, context) -> None:
    """Run full check cycle for one user."""
    user_id = user["id"]
    chat_id = user["chat_id"]
    logger.info("Checking user %s...", user["student_id"])

    scraper = EPUPortalScraper(EPU_PORTAL_URL, user["student_id"], user["password"])
    if not scraper.login():
        db.log_check("portal", "error", "Login failed", user_id)
        return

    now = datetime.now(tz)
    is_monday_morning = (now.weekday() == 0 and now.hour < 8)
    is_first_today = _is_first_check_today(user_id)

    # Get weekly schedule with teacher info
    entries = scraper.get_weekly_schedule()
    entries = scraper.enrich_schedule(entries)

    # Monday morning: full week overview
    if is_monday_morning and entries:
        await notifier.send_weekly_schedule(chat_id, entries)

    # Check for schedule changes
    await _check_schedule_changes(user_id, chat_id, entries, context)

    # First check of the day: today's schedule
    if is_first_today and not is_monday_morning:
        today_str = now.strftime("%d/%m/%Y")
        today_entries = [e for e in entries if e.date == today_str]
        if today_entries:
            await notifier.send_daily_schedule(chat_id, today_entries)

    # Check grades
    await _check_grades(scraper, user_id, chat_id)

    # Check exams
    await _check_exams(scraper, user_id, chat_id)

    db.log_check("portal", "success", user_id=user_id)


def _is_first_check_today(user_id: int) -> bool:
    """Check if this is the first portal check today for a user."""
    import sqlite3
    from src.config import DB_PATH
    try:
        conn = sqlite3.connect(str(DB_PATH))
        row = conn.execute(
            """SELECT MAX(checked_at) FROM check_log
               WHERE check_type='portal' AND status='success' AND user_id=?""",
            (user_id,),
        ).fetchone()
        conn.close()
        if not row or not row[0]:
            return True
        last = datetime.fromisoformat(row[0])
        return last.date() < datetime.now(tz).date()
    except Exception:
        return True


async def _check_schedule_changes(user_id, chat_id, entries, context) -> None:
    """Detect schedule changes and schedule reminders."""
    if not entries:
        return

    now = datetime.now(tz)
    week_key = now.strftime("%G-W%V")
    new_hash = hash_entries(entries)
    old_hash = db.get_schedule_hash(user_id, week_key)

    if new_hash == old_hash:
        return

    if old_hash is not None:
        await notifier.send_schedule_change(chat_id, entries)

    db.save_schedule(user_id, week_key, new_hash, [asdict(e) for e in entries])
    _schedule_reminders(entries, chat_id, context)


async def _check_grades(scraper, user_id, chat_id) -> None:
    """Notify only when grades actually change."""
    entries = scraper.get_grades()
    if not entries:
        return

    old_hashes = db.get_all_grade_hashes(user_id)
    changes = []

    for entry in entries:
        entry_hash = hash_entries([entry])
        old_hash = old_hashes.get(entry.subject_code)
        has_scores = any([entry.regular_scores, entry.midterm_avg,
                         entry.final_score, entry.total])

        if entry_hash != old_hash and has_scores and old_hash is not None:
            changes.append(entry)

        db.save_grade(user_id, entry.subject_code, entry.subject_name,
                     asdict(entry), entry_hash)

    if changes:
        await notifier.send_grade_update(chat_id, changes)


async def _check_exams(scraper, user_id, chat_id) -> None:
    """Check exam schedule for changes."""
    exams = scraper.get_exam_schedule()
    if not exams:
        return

    exam_hash = hashlib.md5(json.dumps(exams, sort_keys=True).encode()).hexdigest()
    old_hash = db.get_schedule_hash(user_id, "exams")

    if exam_hash == old_hash:
        return

    if old_hash is not None:
        await notifier.send_exam_schedule(chat_id, exams)

    db.save_schedule(user_id, "exams", exam_hash, exams)


def _schedule_reminders(entries: list, chat_id: int, context) -> None:
    """Queue 30-min-before reminders for upcoming classes."""
    now = datetime.now(tz)

    for entry in entries:
        try:
            parts = entry.periods.replace("->", "-").replace(" ", "").split("-")
            start_p = int(parts[0])
            end_p = int(parts[-1])

            if start_p not in _PERIOD_TIMES or end_p not in _PERIOD_TIMES:
                continue

            sh, sm = map(int, _PERIOD_TIMES[start_p][0].split(":"))
            eh, em = map(int, _PERIOD_TIMES[end_p][1].split(":"))

            class_date = datetime.strptime(entry.date, "%d/%m/%Y").date()
            class_start = datetime.combine(
                class_date, datetime.min.time().replace(hour=sh, minute=sm), tzinfo=tz)
            class_end = datetime.combine(
                class_date, datetime.min.time().replace(hour=eh, minute=em), tzinfo=tz)

            remind_at = class_start - timedelta(minutes=REMINDER_MINUTES_BEFORE)
            if remind_at <= now:
                continue

            delay = (remind_at - now).total_seconds()
            context.job_queue.run_once(
                _send_reminder, when=delay,
                data={"entry": entry, "chat_id": chat_id, "expires_at": class_end},
                name=f"remind_{chat_id}_{entry.subject_code}_{class_date}",
            )

        except (ValueError, AttributeError) as e:
            logger.warning("Failed to schedule reminder: %s", e)


async def _send_reminder(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Callback for one-shot reminder jobs."""
    data = context.job.data
    await notifier.send_class_reminder(data["chat_id"], data["entry"], data["expires_at"])


async def cleanup_expired(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Delete expired reminder messages."""
    await notifier.delete_expired_messages()


def setup_jobs(job_queue) -> None:
    """Register scheduled jobs at bot startup."""
    for t in CHECK_TIMES:
        job_queue.run_daily(check_all_users, time=t, name=f"check_{t.strftime('%H%M')}")
        logger.info("Scheduled check at %s", t)

    job_queue.run_repeating(cleanup_expired, interval=300, first=60, name="cleanup")
