"""Telegram bot — commands, admin approval, inline callbacks.

Commands: /start, /help, /register, /unregister, /status,
          /check, /schedule, /allschedules, /grades, /exam
Admin approval: new users need admin confirmation via inline buttons.
"""

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from src import database as db
from src.config import ADMIN_USER_ID, EPU_PORTAL_URL, TELEGRAM_BOT_TOKEN, TIMEZONE
from src.scheduler import setup_jobs

logger = logging.getLogger(__name__)
tz = ZoneInfo(TIMEZONE)

_START_TEXT = (
    "🎓 <b>BotEPU — Trợ lý sinh viên EPU</b>\n"
    "━━━━━━━━━━━━━━━━━━━━━━━\n\n"
    "Bot tự động theo dõi portal sinh viên EPU\n"
    "và thông báo cho bạn qua Telegram.\n\n"
    "🔔 <b>Bot sẽ tự động:</b>\n"
    "  • Kiểm tra portal 4 lần/ngày (7h, 12h, 17h, 21h)\n"
    "  • Thông báo lịch học đầu tuần (thứ Hai)\n"
    "  • Thông báo lịch học hàng ngày (nếu có)\n"
    "  • Nhắc nhở 30 phút trước giờ học\n"
    "  • Xóa nhắc nhở sau khi hết giờ học\n"
    "  • Thông báo khi có điểm mới\n"
    "  • Thông báo khi lịch thi được công bố\n"
    "  • Thông báo khi lịch học thay đổi\n\n"
    "📝 <b>Bắt đầu:</b>\n"
    "Gửi /register để đăng ký tài khoản EPU\n\n"
    "📋 <b>Danh sách lệnh:</b>\n"
    "  /help — Trợ giúp\n"
    "  /register — Đăng ký tài khoản\n"
    "  /unregister — Xóa tài khoản\n"
    "  /status — Trạng thái bot\n"
    "  /check — Kiểm tra portal ngay\n"
    "  /schedule — Lịch học tuần này\n"
    "  /allschedules — Lịch học toàn bộ HK\n"
    "  /grades — Xem bảng điểm\n"
    "  /exam — Xem lịch thi"
)


def _require_approved(update: Update) -> dict | None:
    """Get approved user or None."""
    user = db.get_user(update.effective_user.id)
    if not user:
        return None
    if not user["approved"]:
        return None
    return user


# ── Start / Help ──────────────────────────────────────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(_START_TEXT, parse_mode="HTML")


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(_START_TEXT, parse_mode="HTML")


# ── Registration with admin approval ─────────────────────────

async def cmd_register(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Register: /register <student_id> <password>"""
    args = context.args
    if not args or len(args) < 2:
        await update.message.reply_text(
            "📝 <b>Đăng ký tài khoản EPU</b>\n\n"
            "Cú pháp: <code>/register mã_sv mật_khẩu</code>\n\n"
            "💡 Nên gửi trong tin nhắn riêng với bot.",
            parse_mode="HTML",
        )
        return

    student_id = args[0]
    password = " ".join(args[1:])
    tg_user = update.effective_user
    chat_id = update.effective_chat.id

    # Delete message containing password
    try:
        await update.message.delete()
    except Exception:
        pass

    # Check if already registered
    existing = db.get_user(tg_user.id)
    if existing and existing["approved"]:
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"✅ Bạn đã đăng ký với mã SV: <code>{existing['student_id']}</code>",
            parse_mode="HTML",
        )
        return

    # Test login
    await context.bot.send_message(chat_id=chat_id, text=f"⏳ Đang kiểm tra tài khoản {student_id}...")

    from src.scraper import EPUPortalScraper
    scraper = EPUPortalScraper(EPU_PORTAL_URL, student_id, password)
    if not scraper.login():
        await context.bot.send_message(
            chat_id=chat_id, text="❌ Đăng nhập thất bại. Kiểm tra lại mã SV và mật khẩu.")
        return

    # Save as pending (approved=0)
    db.register_user(tg_user.id, student_id, password, chat_id)

    await context.bot.send_message(
        chat_id=chat_id,
        text="✅ Đăng nhập thành công!\n⏳ Đang chờ admin duyệt...",
    )

    # Send approval request to admin
    user_name = tg_user.full_name or tg_user.username or str(tg_user.id)
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Duyệt", callback_data=f"approve_{tg_user.id}"),
            InlineKeyboardButton("❌ Từ chối", callback_data=f"reject_{tg_user.id}"),
        ]
    ])

    await context.bot.send_message(
        chat_id=ADMIN_USER_ID,
        text=(
            f"📝 <b>Yêu cầu đăng ký mới</b>\n"
            f"{'─' * 25}\n"
            f"👤 {user_name}\n"
            f"🆔 Telegram ID: <code>{tg_user.id}</code>\n"
            f"🎓 Mã SV: <code>{student_id}</code>\n"
            f"💬 Chat ID: <code>{chat_id}</code>"
        ),
        parse_mode="HTML",
        reply_markup=keyboard,
    )


async def handle_approval(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle admin approval/rejection via inline buttons."""
    query = update.callback_query
    await query.answer()

    if query.from_user.id != ADMIN_USER_ID:
        return

    data = query.data
    action, tg_user_id_str = data.split("_", 1)
    tg_user_id = int(tg_user_id_str)
    user = db.get_user(tg_user_id)

    if not user:
        await query.edit_message_text("❌ User không tồn tại.")
        return

    if action == "approve":
        db.approve_user(tg_user_id)
        await query.edit_message_text(
            f"✅ Đã duyệt: {user['student_id']} (ID: {tg_user_id})")
        await context.bot.send_message(
            chat_id=user["chat_id"],
            text="✅ <b>Tài khoản đã được duyệt!</b>\n\n"
                 "Bot sẽ tự động thông báo lịch học, điểm, lịch thi.\n"
                 "Dùng /help để xem danh sách lệnh.",
            parse_mode="HTML",
        )

    elif action == "reject":
        db.reject_user(tg_user_id)
        await query.edit_message_text(
            f"❌ Đã từ chối: {user['student_id']} (ID: {tg_user_id})")
        await context.bot.send_message(
            chat_id=user["chat_id"],
            text="❌ Yêu cầu đăng ký bị từ chối.",
        )


async def cmd_unregister(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    removed = db.remove_user(update.effective_user.id)
    if removed:
        await update.message.reply_text("✅ Đã xóa tài khoản.")
    else:
        await update.message.reply_text("❌ Bạn chưa đăng ký.")


# ── Status ────────────────────────────────────────────────────

async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    now = datetime.now(tz).strftime("%d/%m/%Y %H:%M")
    users = db.get_all_users()
    approved = len([u for u in users if u["approved"]])
    user = db.get_user(update.effective_user.id)

    if user:
        status = "✅ Đã duyệt" if user["approved"] else "⏳ Chờ duyệt"
        reg = f"🎓 {user['student_id']} — {status}"
    else:
        reg = "❌ Chưa đăng ký (/register)"

    text = (
        f"🤖 <b>BotEPU</b>\n{'─' * 25}\n"
        f"⏰ {now}\n✅ Đang hoạt động\n"
        f"👥 {approved} người dùng\n{reg}"
    )
    await update.message.reply_text(text, parse_mode="HTML")


# ── Portal commands (require approved user) ───────────────────

async def cmd_check(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = _require_approved(update)
    if not user:
        await update.message.reply_text("❌ Chưa đăng ký hoặc chưa được duyệt.")
        return
    await update.message.reply_text("⏳ Đang kiểm tra portal...")
    from src.scheduler import _check_user
    await _check_user(user, context)
    await update.message.reply_text("✅ Hoàn tất!")


async def cmd_schedule(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = _require_approved(update)
    if not user:
        await update.message.reply_text("❌ Chưa đăng ký hoặc chưa được duyệt.")
        return

    await update.message.reply_text("⏳ Đang lấy lịch học tuần...")
    from src.notifier import format_weekly_schedule
    from src.scraper import EPUPortalScraper

    scraper = EPUPortalScraper(EPU_PORTAL_URL, user["student_id"], user["password"])
    if not scraper.login():
        await update.message.reply_text("❌ Đăng nhập thất bại")
        return

    entries = scraper.get_weekly_schedule()
    entries = scraper.enrich_schedule(entries)
    if entries:
        await update.message.reply_text(format_weekly_schedule(entries), parse_mode="HTML")
    else:
        await update.message.reply_text("📅 Tuần này không có lịch học")


async def cmd_allschedules(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show full semester schedule from XemLichHoc.aspx."""
    user = _require_approved(update)
    if not user:
        await update.message.reply_text("❌ Chưa đăng ký hoặc chưa được duyệt.")
        return

    await update.message.reply_text("⏳ Đang lấy lịch học toàn bộ HK...")
    from src.notifier import format_all_schedules
    from src.scraper import EPUPortalScraper

    scraper = EPUPortalScraper(EPU_PORTAL_URL, user["student_id"], user["password"])
    if not scraper.login():
        await update.message.reply_text("❌ Đăng nhập thất bại")
        return

    entries = scraper.get_semester_schedule()
    if entries:
        text = format_all_schedules(entries)
        # Split if too long (Telegram limit 4096 chars)
        if len(text) > 4000:
            parts = text.split("\n\n")
            chunk = ""
            for part in parts:
                if len(chunk) + len(part) > 3900:
                    await update.message.reply_text(chunk, parse_mode="HTML")
                    chunk = part
                else:
                    chunk += "\n\n" + part if chunk else part
            if chunk:
                await update.message.reply_text(chunk, parse_mode="HTML")
        else:
            await update.message.reply_text(text, parse_mode="HTML")
    else:
        await update.message.reply_text("📅 Chưa có lịch học")


async def cmd_grades(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = _require_approved(update)
    if not user:
        await update.message.reply_text("❌ Chưa đăng ký hoặc chưa được duyệt.")
        return

    await update.message.reply_text("⏳ Đang lấy bảng điểm...")
    from src.notifier import format_grades
    from src.scraper import EPUPortalScraper

    scraper = EPUPortalScraper(EPU_PORTAL_URL, user["student_id"], user["password"])
    if not scraper.login():
        await update.message.reply_text("❌ Đăng nhập thất bại")
        return

    entries = scraper.get_grades()
    scored = [g for g in entries if any([g.regular_scores, g.midterm_avg,
                                        g.final_score, g.total])]
    if scored:
        await update.message.reply_text(format_grades(scored), parse_mode="HTML")
    else:
        await update.message.reply_text("📊 Chưa có điểm nào")


async def cmd_exam(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = _require_approved(update)
    if not user:
        await update.message.reply_text("❌ Chưa đăng ký hoặc chưa được duyệt.")
        return

    await update.message.reply_text("⏳ Đang lấy lịch thi...")
    from src.notifier import format_exam_schedule
    from src.scraper import EPUPortalScraper

    scraper = EPUPortalScraper(EPU_PORTAL_URL, user["student_id"], user["password"])
    if not scraper.login():
        await update.message.reply_text("❌ Đăng nhập thất bại")
        return

    exams = scraper.get_exam_schedule()
    await update.message.reply_text(format_exam_schedule(exams), parse_mode="HTML")


# ── Bot factory ───────────────────────────────────────────────

def create_bot() -> Application:
    """Build and configure the bot application."""
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("register", cmd_register))
    app.add_handler(CommandHandler("unregister", cmd_unregister))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("check", cmd_check))
    app.add_handler(CommandHandler("schedule", cmd_schedule))
    app.add_handler(CommandHandler("allschedules", cmd_allschedules))
    app.add_handler(CommandHandler("grades", cmd_grades))
    app.add_handler(CommandHandler("exam", cmd_exam))
    app.add_handler(CallbackQueryHandler(handle_approval, pattern=r"^(approve|reject)_"))

    setup_jobs(app.job_queue)
    logger.info("Bot created with %d handlers", len(app.handlers[0]) + 1)
    return app
