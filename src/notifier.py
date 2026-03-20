"""Telegram notification — beautiful, readable message formatting.

Design principles:
- One message at a time, never spam
- Use emoji as visual anchors, not decoration
- Monospace blocks for aligned data
- Clear visual hierarchy with separators
"""

import logging
from datetime import datetime

from telegram import Bot
from telegram.constants import ParseMode

from src import database as db
from src.config import TELEGRAM_BOT_TOKEN
from src.scraper import GradeEntry, ScheduleEntry

logger = logging.getLogger(__name__)

bot = Bot(token=TELEGRAM_BOT_TOKEN)

# Period start/end times for display
_PERIOD_TIMES = {
    1:  ("07:00", "07:50"),   2: ("07:55", "08:45"),
    3:  ("08:50", "09:40"),   4: ("09:50", "10:40"),
    5:  ("10:45", "11:35"),   6: ("12:30", "13:20"),
    7:  ("13:25", "14:15"),   8: ("14:20", "15:10"),
    9:  ("15:20", "16:10"),  10: ("16:15", "17:05"),
    11: ("17:30", "18:20"),  12: ("18:25", "19:15"),
    13: ("19:20", "20:10"),  14: ("20:15", "21:05"),
}


async def send_message(chat_id: int, text: str, msg_type: str,
                       expires_at: datetime | None = None) -> None:
    """Send message to a specific chat and record for optional deletion."""
    try:
        msg = await bot.send_message(
            chat_id=chat_id, text=text, parse_mode=ParseMode.HTML,
        )
        db.save_message(chat_id, msg.message_id, None, msg_type, expires_at)
        logger.info("Sent %s message (id=%d) to %d", msg_type, msg.message_id, chat_id)
    except Exception as e:
        logger.error("Failed to send message: %s", e)


async def delete_expired_messages() -> None:
    """Delete messages past their expiry time."""
    for record in db.get_expired_messages():
        try:
            await bot.delete_message(chat_id=record["chat_id"], message_id=record["message_id"])
        except Exception as e:
            logger.warning("Failed to delete message %d: %s", record["message_id"], e)
        db.delete_message_record(record["id"])


def _period_range_to_time(periods: str) -> tuple[str, str]:
    """Convert period range '1-14' to ('07:00', '21:05')."""
    parts = periods.replace("->", "-").replace(" ", "").split("-")
    start_p = int(parts[0])
    end_p = int(parts[-1])
    start = _PERIOD_TIMES.get(start_p, ("??:??",))[0]
    end = _PERIOD_TIMES.get(end_p, ("??:??", "??:??"))[1]
    return start, end


# ── Weekly schedule (Monday morning) ──────────────────────────

async def send_weekly_schedule(chat_id: int, entries: list[ScheduleEntry]) -> None:
    """Send full week overview on Monday morning."""
    if not entries:
        return
    await send_message(chat_id, format_weekly_schedule(entries), "weekly_schedule")


def format_weekly_schedule(entries: list[ScheduleEntry]) -> str:
    """Format full week schedule — clean and scannable."""
    # Group by date
    by_date: dict[str, list[ScheduleEntry]] = {}
    for e in entries:
        by_date.setdefault(e.date, []).append(e)

    lines = ["📅 <b>LỊCH HỌC TUẦN NÀY</b>"]

    for date_key, day_entries in by_date.items():
        day = day_entries[0].day_of_week
        lines.append(f"\n{'─' * 25}")
        lines.append(f"📌 <b>{day} — {date_key}</b>")

        for e in day_entries:
            start, end = _period_range_to_time(e.periods)
            teacher_line = f"\n   👤 {e.teacher}" if e.teacher else ""
            lines.append(
                f"\n   🕐 <code>{start} → {end}</code>  (Tiết {e.periods})"
                f"\n   📚 {e.subject}"
                f"\n   📍 Phòng {e.room}"
                f"{teacher_line}"
            )

    return "\n".join(lines)


# ── Daily schedule (each morning) ─────────────────────────────

async def send_daily_schedule(chat_id: int, entries: list[ScheduleEntry]) -> None:
    """Send today's schedule if there are classes."""
    if not entries:
        return
    await send_message(chat_id, format_daily_schedule(entries), "daily_schedule")


def format_daily_schedule(entries: list[ScheduleEntry]) -> str:
    """Format today's classes — compact daily view."""
    day = entries[0].day_of_week
    date = entries[0].date

    lines = [f"📅 <b>LỊCH HỌC HÔM NAY — {day} {date}</b>\n"]

    for e in entries:
        start, end = _period_range_to_time(e.periods)
        teacher_line = f"   👤 {e.teacher}\n" if e.teacher else ""
        lines.append(
            f"🕐 <code>{start} → {end}</code>  (Tiết {e.periods})\n"
            f"   📚 {e.subject}\n"
            f"   📍 Phòng {e.room}\n"
            f"{teacher_line}"
        )

    return "\n".join(lines)


# ── Schedule change notification ──────────────────────────────

async def send_schedule_change(chat_id: int, entries: list[ScheduleEntry]) -> None:
    """Notify about schedule changes."""
    if not entries:
        return

    lines = ["⚠️ <b>THAY ĐỔI LỊCH HỌC</b>\n"]
    for e in entries:
        start, end = _period_range_to_time(e.periods)
        teacher_line = f"   👤 {e.teacher}\n" if e.teacher else ""
        lines.append(
            f"📌 <b>{e.day_of_week} — {e.date}</b>\n"
            f"   🕐 <code>{start} → {end}</code>  (Tiết {e.periods})\n"
            f"   📚 {e.subject}\n"
            f"   📍 Phòng {e.room}\n"
            f"{teacher_line}"
        )

    await send_message(chat_id, "\n".join(lines), "schedule_change")


# ── Class reminder (30 min before) ────────────────────────────

async def send_class_reminder(chat_id: int, entry: ScheduleEntry,
                              expires_at: datetime) -> None:
    """Send reminder 30 min before class, auto-deleted after."""
    start, end = _period_range_to_time(entry.periods)
    teacher_line = f"👤 {entry.teacher}\n" if entry.teacher else ""

    text = (
        f"⏰ <b>SẮP ĐẾN GIỜ HỌC!</b>\n"
        f"{'─' * 25}\n"
        f"📚 <b>{entry.subject}</b>\n"
        f"🕐 {start} → {end}  (Tiết {entry.periods})\n"
        f"📍 Phòng {entry.room}\n"
        f"{teacher_line}"
        f"📅 {entry.day_of_week} {entry.date}"
    )
    await send_message(chat_id, text, "reminder", expires_at)


# ── Grade notification (only new/changed) ─────────────────────

async def send_grade_update(chat_id: int, entries: list[GradeEntry]) -> None:
    """Send grade update — only scores that actually changed."""
    if not entries:
        return
    await send_message(chat_id, format_grades(entries), "grade")


def format_grades(entries: list[GradeEntry]) -> str:
    """Format grades — horizontal scores for easy scanning."""
    lines = ["📊 <b>ĐIỂM MỚI CẬP NHẬT</b>\n"]

    for g in entries:
        # Build horizontal score line
        parts = []
        if g.regular_scores:
            parts.append(f"TX: {g.regular_scores}")
        if g.midterm_avg:
            parts.append(f"GK: {g.midterm_avg}")
        if g.final_score:
            parts.append(f"CK: {g.final_score}")
        if g.total:
            parts.append(f"<b>TK: {g.total}</b>")
        if g.grade_letter:
            parts.append(g.grade_letter)

        score_line = " · ".join(parts) if parts else "Chưa có điểm"
        note = f"  ⚠️ {g.note}" if g.note else ""

        lines.append(f"📚 <b>{g.subject_name}</b> ({g.credits} TC){note}")
        lines.append(f"   {score_line}\n")

    return "\n".join(lines)


# ── Full semester schedule ────────────────────────────────────

def _clean_subject(name: str) -> str:
    """Remove verbose parts like '(Lý thuyết: 45 tiết)' from subject name."""
    import re
    return re.sub(r"\(.*?\)", "", name).strip()


def _clean_teacher(name: str) -> str:
    """Fix double spaces in teacher names."""
    return " ".join(name.split())


def _format_date_range(raw: str) -> str:
    """Convert 'Từ:19-05-2026Đến:19-05-2026' to '19/05/2026'."""
    import re
    dates = re.findall(r"(\d{2})-(\d{2})-(\d{4})", raw)
    if not dates:
        return raw
    formatted = [f"{d}/{m}/{y}" for d, m, y in dates]
    if len(formatted) == 2 and formatted[0] == formatted[1]:
        return formatted[0]
    return " → ".join(formatted)


def format_all_schedules(entries: list[dict]) -> str:
    """Format full semester schedule — grouped by subject for clarity."""
    if not entries:
        return "📅 Chưa có lịch học"

    # Group by subject code
    by_subject: dict[str, list[dict]] = {}
    for e in entries:
        code = e.get("code", "")
        by_subject.setdefault(code, []).append(e)

    lines = ["📅 <b>LỊCH HỌC TOÀN BỘ HỌC KỲ</b>"]

    for code, sessions in by_subject.items():
        first = sessions[0]
        subject = _clean_subject(first.get("subject", ""))
        teacher = _clean_teacher(first.get("teacher", ""))

        lines.append(f"\n{'─' * 25}")
        lines.append(f"📚 <b>{subject}</b>")
        lines.append(f"👤 {teacher}")

        for s in sessions:
            periods = s.get("periods", "").replace(" ", "")
            start, end = _period_range_to_time(periods.replace("->", "-"))
            date = _format_date_range(s.get("date_range", ""))
            day = s.get("day", "")
            room = s.get("room", "")

            lines.append(f"  📅 {day} {date}  🕐 {start}–{end}  📍{room}")

    return "\n".join(lines)


# ── Exam schedule ─────────────────────────────────────────────

async def send_exam_schedule(chat_id: int, exams: list[dict]) -> None:
    """Send exam schedule notification."""
    if not exams:
        return

    lines = ["📝 <b>LỊCH THI</b>\n"]
    for e in exams:
        lines.append(
            f"📚 <b>{e.get('subject', '')}</b>\n"
            f"   📅 {e.get('date', '')}  🕐 {e.get('time', '')}\n"
            f"   📍 {e.get('room', '')}\n"
        )

    await send_message(chat_id, "\n".join(lines), "exam")


def format_exam_schedule(exams: list[dict]) -> str:
    """Format exam schedule for /exam command."""
    if not exams:
        return "📝 Chưa có lịch thi"

    lines = ["📝 <b>LỊCH THI</b>\n"]
    current_sem = ""
    for e in exams:
        sem = e.get("semester", "")
        if sem != current_sem:
            current_sem = sem
            lines.append(f"\n📌 <b>{sem}</b>")

        lines.append(
            f"📚 <b>{e.get('subject', '')}</b>\n"
            f"   📅 {e.get('date', '')}  🕐 {e.get('time', '')}\n"
            f"   📍 {e.get('room', '')}\n"
        )

    return "\n".join(lines)
