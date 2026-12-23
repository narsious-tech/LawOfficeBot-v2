"""Unified, role-aware command centre for the Law Office OS.

This module extends the earlier Sprint 19 Office OS instead of replacing it.
It keeps a single registry for the interactive /menu and searchable
/command(s) directory.  Actual authorization remains enforced by each feature
handler as a second line of defence.
"""
from __future__ import annotations

import asyncio
import html
import logging
from dataclasses import dataclass
from types import SimpleNamespace

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatType, ParseMode
from telegram.error import BadRequest
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, ContextTypes

from commands.schedule_status import schedule_status
from services.winter_duty_roster import render_winter_duty_roster
from services.access_policy import ROLE_RANK, required_level_for_command, resolve_identity

logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class MenuItem:
    key: str
    label: str
    command: str
    description: str
    category: str
    audience: str = "staff"  # staff, supervisor, admin
    direct: bool = True
    usage: str | None = None


CATEGORIES = {
    "court": ("⚖️", "Court Operations"),
    "cases": ("📂", "Cases & Clients"),
    "work": ("✅", "Work"),
    "documents": ("📁", "Files & Drive"),
    "staff": ("👥", "Staff & Attendance"),
    "accounts": ("💰", "Accounts"),
    "communications": ("💬", "Communications"),
    "ai": ("🧠", "Ajay AI"),
    "admin": ("⚙️", "Maintenance"),
}


ITEMS = (
    # Court operations
    MenuItem("morning", "🌅 Morning Dashboard", "morningdashboard", "Executive morning briefing.", "court"),
    MenuItem("today", "📅 Today's Hearings", "todayhearings", "Hearings listed today.", "court"),
    MenuItem("live", "🔴 Live Hearings", "livehearings", "Live court board and hearing completion.", "court"),
    MenuItem("tomorrow", "🗓 Tomorrow Cause List", "tomorrowcause", "Tomorrow's cause list.", "court"),
    MenuItem("readiness", "🧭 Hearing Readiness", "readiness", "Preparation and file readiness.", "court"),
    MenuItem("causepdf", "🖨 Printable Cause List", "printablecauselist", "Printable cause-list output.", "court", "supervisor"),
    MenuItem("ecourts", "🏛 eCourts Desk", "ecourts", "Reconciliation, orders and review queues.", "court", "admin"),
    MenuItem("ecdatecheck", "📅 Verify Hearing Dates", "ecourtsdatecheck", "Compare staff dates with delayed eCourts updates.", "court", "admin"),
    MenuItem("ecwork", "🤖 eCourts AI Work", "ecourtswork", "AI work proposals awaiting approval.", "court", "admin"),

    MenuItem("ejagriti", "🏛 e-Jagriti Desk", "ejagriti", "Consumer commission case verification and orders.", "court", "admin"),
    MenuItem("ejagritireview", "🛡 e-Jagriti Review", "ejagritireview", "Review verified consumer-case date changes.", "court", "admin"),

    MenuItem("heavydates", "📊 Heavy Hearing Dates", "heavydates", "Forecast busy court dates.", "court"),
    MenuItem("judgeleave", "📄 Record Judge Leave", "judgeleave", "In the private bot chat, enter the court date and attach the original PDF. Available to Ajay, Priya, Preet and Isha.", "court", direct=False, usage="/judgeleave DD-MM-YYYY"),

    MenuItem("dutyroster", "📋 Winter Duty Roster", "dutyroster", "Ludhiana urgent-duty roster for 25 December 2026 to 1 January 2027; optional date lookup.", "court", usage="/dutyroster [DD-MM-YYYY]"),

    # Cases and clients
    MenuItem("findcase", "🔎 Find Case", "findcase", "Search by case, party or client.", "cases", direct=False, usage="/findcase CASE_OR_PARTY"),
    MenuItem("case", "⚖️ Case Details", "case", "Open a specific case.", "cases", direct=False, usage="/case CASE_NUMBER"),
    MenuItem("workspace", "🗂 Case Workspace", "caseworkspace", "Unified case workspace.", "cases", direct=False, usage="/caseworkspace CASE_NUMBER"),
    MenuItem("pendingcases", "📌 Pending Cases", "pendingcases", "Cases requiring next-date attention.", "cases"),
    MenuItem("newcase", "➕ New Case", "newcase", "Guided new-case workflow.", "cases", "supervisor", direct=False, usage="/newcase"),
    MenuItem("timeline", "🕘 Client Timeline", "clienttimeline", "Case/client procedural timeline.", "cases", direct=False, usage="/clienttimeline CASE_NUMBER"),
    MenuItem("verification", "📱 Client Verification", "pendingclientverification", "Pending client confirmations.", "cases", "supervisor"),
    MenuItem("mobileaudit", "📊 Mobile Data Audit", "mobileaudit", "Client mobile-number coverage and link health.", "cases", "supervisor"),
    MenuItem("missingmobiles", "📵 Missing Mobiles", "missingmobilesreport", "Cases missing usable client mobile numbers.", "cases", "supervisor"),
    MenuItem("mobilequeue", "📱 Mobile Update Queue", "mobileupdatequeue", "Client-wise Advocate Diaries mobile update checklist.", "cases", "supervisor"),
    MenuItem("mobilequeuesummary", "📈 Mobile Queue Summary", "mobileupdatequeuesummary", "Mobile update workload totals.", "cases", "supervisor"),
    MenuItem("repairmobiles", "🛠 Repair Mobile Links", "repairmobiles", "Repair client links and locally recoverable mobile data.", "cases", "admin"),

    # Work
    MenuItem("mydashboard", "👤 My Dashboard", "mydashboard", "Personal workload dashboard.", "work"),
    MenuItem("work", "📋 Work", "work", "Your work and the office work queue.", "work"),
    MenuItem("assigntask", "➕ Create Office Work", "assigntask", "Create and assign work that was not entered in Advocate Diaries.", "work", "supervisor", False, "/work new STAFF DESCRIPTION | DD-MM-YYYY 6:00 PM"),
    MenuItem("workcontrol", "🧑‍💼 Work Control", "workcontrol", "Assignment control and reconciliation.", "work", "supervisor"),

    # Documents
    MenuItem("latestfiles", "🕒 Latest Files", "latestfiles", "Recently uploaded case files.", "documents"),
    MenuItem("files", "📁 Case Files", "files", "Documents linked to a case.", "documents", direct=False, usage="/files CASE_NUMBER"),
    MenuItem("upload", "⬆️ Upload Document", "upload", "Upload to a case Drive folder.", "documents", direct=False, usage="/upload CASE_NUMBER"),
    MenuItem("docsearch", "🔍 Document Search", "docsearch", "Search indexed documents.", "documents", direct=False, usage="/docsearch KEYWORD"),
    MenuItem("casefolder", "☁️ Drive Folder", "casefolder", "Create or open a case folder.", "documents", "supervisor", False, "/casefolder CASE_NUMBER"),
    MenuItem("filesready", "✅ Files Ready", "filesready", "Tomorrow's physical-file readiness.", "documents", "supervisor"),

    MenuItem("eveningdashboard", "🌆 Evening File Plan", "eveningdashboard", "Calendar-aware next-court-day file selection.", "documents", "supervisor"),

    # Staff
    MenuItem("checkin", "🟢 Check In", "checkin", "Open attendance check-in.", "staff"),
    MenuItem("checkout", "🔴 Check Out", "checkout", "Record attendance checkout.", "staff"),
    MenuItem("attendanceapp", "📍 Attendance App", "attendanceapp", "Open the attendance web app.", "staff"),
    MenuItem("who", "👥 Who Is In Office", "whoinoffice", "Current office attendance.", "staff"),
    MenuItem("attendtoday", "📊 Today's Attendance", "attendancetoday", "Today's attendance report.", "staff", "supervisor"),
    MenuItem("staffattendance", "📆 Staff Attendance", "staffattendance", "Staff attendance history.", "staff", "supervisor", False, "/staffattendance STAFF"),
    MenuItem("linkedstaff", "🔗 Linked Staff", "linkedstaff", "Review Telegram/staff links.", "staff", "admin"),

    # Accounts
    MenuItem("ledger", "📒 Office Ledger", "ledger", "Income, expenses and cash box.", "accounts", "supervisor"),
    MenuItem("loanledger", "🏦 Private Loan Ledger", "loanledger", "Administrator-only loan accounts.", "accounts", "admin"),
    MenuItem("pendingfees", "🧾 Pending Fees", "pendingfees", "Cases with outstanding fees.", "accounts", "supervisor"),

    # Communications
    MenuItem("welcomeclient", "👋 Welcome Client", "welcomeclient", "Prepare and send the client welcome workflow.", "communications", "supervisor", False, "/welcomeclient CASE_NUMBER"),
    MenuItem("newcasewelcome", "📨 New Case Welcome", "newcasewelcome", "Full welcome and verification message for a new case.", "communications", "supervisor", False, "/newcasewelcome CASE_NUMBER"),
    MenuItem("emailstatus", "📨 Email Alert Status", "emailalertstatus", "Gmail and Yahoo monitoring health.", "communications", "supervisor"),
    MenuItem("messagehistory", "💬 Message History", "messagehistory", "Client communication history.", "communications", "supervisor"),
    MenuItem("whatsapp", "🟢 WhatsApp Desk", "whatsappstatus", "WhatsApp Cloud API operations.", "communications", "admin"),

    # AI
    MenuItem("aihome", "🧠 Ajay AI", "ai", "Private legal intelligence workspace.", "ai", "admin"),

    # Admin/system
    MenuItem("officestatus", "🏢 Office Status", "officestatus", "Operational status overview.", "staff", "supervisor"),
    MenuItem("schedule", "📅 Scheduled Jobs", "schedule", "View the next scheduled times in IST.", "admin", "admin"),
    MenuItem("mobilesync", "🔄 Advocate Diaries Sync", "synccasesv3", "Synchronize Advocate Diaries cases and client contact data.", "admin", "admin", direct=False),
    MenuItem("emailtest", "🧪 Test Email Alerts", "testemailalerts", "Run the email monitor now.", "admin", "admin", direct=False),
    MenuItem("testwa", "🧪 Test WhatsApp", "testwhatsapp", "Submits a real test message to the number provided.", "admin", "admin", direct=False, usage="/testwhatsapp PHONE"),
    MenuItem("repairwork", "🔧 Repair Work Links", "repairworklinks", "Inspect guidance for repairing Advocate Diaries work links.", "admin", "admin", direct=False),
    MenuItem("ecinspect", "🔎 Inspect eCourts Case", "ecourtsinspect", "Inspect a case from the eCourts desk.", "admin", "admin", direct=False, usage="/ecourtsinspect CNR"),
    MenuItem("activityfeed", "🔔 Staff Activity Feed", "activityfeed", "Every retained staff interaction with the bot.", "admin", "admin"),
    MenuItem("activitystatus", "🛡 Activity Feed Status", "activitystatus", "Check private staff-monitoring delivery health.", "admin", "admin"),
    MenuItem("chatid", "🪪 My Telegram ID", "mychatid", "Show chat and user identifiers.", "staff"),
)

ITEM_BY_KEY = {item.key: item for item in ITEMS}


def _user_level(user_id: int | None) -> tuple[str, str]:
    identity = resolve_identity(user_id)
    return identity.level, identity.name


def _allowed(item: MenuItem, level: str) -> bool:
    rank = ROLE_RANK.get(level, -1)
    return rank >= max(ROLE_RANK[item.audience], ROLE_RANK[required_level_for_command(item.command)])


def _visible_items(level: str, category: str | None = None) -> list[MenuItem]:
    return [
        item for item in ITEMS
        if _allowed(item, level) and (category is None or item.category == category)
    ]


DAILY_CATEGORIES = ("court", "cases", "work", "documents", "staff")


def _home_keyboard(level: str, *, more: bool = False) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    visible_categories = [
        key for key in CATEGORIES
        if _visible_items(level, key) and ((key not in DAILY_CATEGORIES) == more)
    ]
    for index in range(0, len(visible_categories), 2):
        row = []
        for key in visible_categories[index:index + 2]:
            icon, label = CATEGORIES[key]
            row.append(InlineKeyboardButton(f"{icon} {label}", callback_data=f"cc:c:{key}"))
        rows.append(row)
    if more:
        rows.append([InlineKeyboardButton("⬅️ Main Menu", callback_data="cc:home")])
    elif any(_visible_items(level, key) for key in CATEGORIES if key not in DAILY_CATEGORIES):
        rows.append([InlineKeyboardButton("More", callback_data="cc:more")])
    rows.append([
        InlineKeyboardButton("🔎 Find Command", callback_data="cc:search"),
        InlineKeyboardButton("❌ Close", callback_data="cc:close"),
    ])
    return InlineKeyboardMarkup(rows)


def _category_keyboard(level: str, category: str) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(item.label, callback_data=f"cc:i:{item.key}")]
        for item in _visible_items(level, category)
    ]
    rows.append([
        InlineKeyboardButton("⬅️ Menu", callback_data="cc:home"),
        InlineKeyboardButton("❌ Close", callback_data="cc:close"),
    ])
    return InlineKeyboardMarkup(rows)


def _home_text(level: str, name: str) -> str:
    if level == "unlinked":
        return "🏛 <b>LAW OFFICE</b>\n\nAsk the office administrator to link your staff account."
    role = {"admin": "Administrator", "supervisor": "Supervisor", "staff": "Staff"}[level]
    return (
        "🏛 <b>LAW OFFICE</b>\n\n"
        f"👤 {html.escape(name)} · <b>{role}</b>\n\n"
        "Choose an office module."
    )


async def menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    del context
    if not update.effective_message:
        return
    try:
        level, name = await asyncio.to_thread(_user_level, update.effective_user.id if update.effective_user else None)
        await update.effective_message.reply_text(
            _home_text(level, name),
            parse_mode=ParseMode.HTML,
            reply_markup=_home_keyboard(level) if level != "unlinked" else None,
        )
    except Exception:
        logger.exception("Unified command centre failed to open")
        await update.effective_message.reply_text(
            "⚠️ The office menu could not be opened. Try /menu again."
        )


async def command_directory(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_message:
        return
    level, _ = await asyncio.to_thread(_user_level, update.effective_user.id if update.effective_user else None)
    query = " ".join(context.args or []).strip().lower()
    items = [item for key in CATEGORIES if key != "admin" for item in _visible_items(level, key)]
    if query:
        items = [
            item for item in items
            if query in item.command.lower()
            or query in item.label.lower()
            or query in item.description.lower()
        ]
    if not items:
        await update.effective_message.reply_text(
            f"No authorised command matched “{html.escape(query)}”.\n\n"
            "Use /commands without a search term or open /menu."
        )
        return
    lines = ["📚 <b>COMMAND DIRECTORY</b>"]
    if query:
        lines.append(f"Search: <code>{html.escape(query)}</code>")
    current = None
    for item in items:
        if item.category != current:
            current = item.category
            icon, label = CATEGORIES[current]
            lines.extend(["", f"{icon} <b>{label.upper()}</b>"])
        usage = item.usage or f"/{item.command}"
        lines.append(f"<code>{html.escape(usage)}</code> — {html.escape(item.description)}")
    lines.extend(["", "Search example: <code>/commands attendance</code>", "Interactive view: /menu"])
    text = "\n".join(lines)
    # The authorised directory can be long; split at category-safe line boundaries.
    while text:
        if len(text) <= 3900:
            chunk, text = text, ""
        else:
            cut = text.rfind("\n", 0, 3900)
            cut = cut if cut > 0 else 3900
            chunk, text = text[:cut], text[cut:].lstrip()
        await update.effective_message.reply_text(chunk, parse_mode=ParseMode.HTML)


async def _edit_or_reply(query, text: str, keyboard: InlineKeyboardMarkup | None = None) -> None:
    try:
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
    except BadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def _invoke_registered_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    command: str,
) -> bool:
    """Invoke an already-registered simple CommandHandler.

    Conversation entry points remain instruction-only because starting a
    ConversationHandler from another handler would bypass its state tracking.
    """
    for group in sorted(context.application.handlers):
        for handler in context.application.handlers[group]:
            if isinstance(handler, CommandHandler) and command in handler.commands:
                command_update = SimpleNamespace(
                    effective_message=update.effective_message,
                    message=update.effective_message,
                    effective_user=update.effective_user,
                    effective_chat=update.effective_chat,
                    callback_query=None,
                )
                original_args = context.args
                try:
                    context.args = []
                    await handler.callback(command_update, context)
                finally:
                    context.args = original_args
                return True
    return False


async def command_centre_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    parts = (query.data or "").split(":")
    action = parts[1] if len(parts) > 1 else "home"
    user_id = update.effective_user.id if update.effective_user else None
    level, name = await asyncio.to_thread(_user_level, user_id)

    if action == "close":
        await _edit_or_reply(query, "✅ Command Centre closed.\n\nOpen it anytime with /menu.")
        return
    if action == "more":
        await _edit_or_reply(query, "More office modules", _home_keyboard(level, more=True))
        return
    if action == "home":
        await _edit_or_reply(query, _home_text(level, name), _home_keyboard(level))
        return
    if action == "search":
        await _edit_or_reply(
            query,
            "🔎 <b>FIND A COMMAND</b>\n\n"
            "Send <code>/commands KEYWORD</code>\n\n"
            "Examples:\n"
            "• <code>/commands attendance</code>\n"
            "• <code>/commands document</code>\n"
            "• <code>/commands eCourts</code>",
            InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Menu", callback_data="cc:home")]]),
        )
        return
    if action == "c" and len(parts) > 2:
        category = parts[2]
        if category not in CATEGORIES or not _visible_items(level, category):
            await query.message.reply_text("This module is not available for your account.")
            return
        if category == "admin" and update.effective_chat.type != ChatType.PRIVATE:
            await query.message.reply_text("Open /admin in your private bot chat.")
            return
        icon, label = CATEGORIES[category]
        await _edit_or_reply(
            query,
            f"{icon} <b>{label.upper()}</b>\n\nChoose an action.",
            _category_keyboard(level, category),
        )
        return
    if action != "i" or len(parts) < 3:
        return

    item = ITEM_BY_KEY.get(parts[2])
    if not item or not _allowed(item, level):
        await query.message.reply_text("You are not authorised for this action.")
        return

    if item.category == "admin" and update.effective_chat.type != ChatType.PRIVATE:
        await query.message.reply_text("Open /admin in your private bot chat.")
        return
    if not item.direct:
        usage = item.usage or f"/{item.command}"
        await _edit_or_reply(
            query,
            f"{item.label}\n\n{html.escape(item.description)}\n\n"
            f"Send:\n<code>{html.escape(usage)}</code>",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("⬅️ Back", callback_data=f"cc:c:{item.category}")],
                [InlineKeyboardButton("🏛 Main Menu", callback_data="cc:home")],
            ]),
        )
        return

    invoked = await _invoke_registered_command(update, context, item.command)
    if not invoked:
        await query.message.reply_text(
            f"{item.label}\n\nSend <code>/{html.escape(item.command)}</code> to open this feature.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Menu", callback_data="cc:home")]]),
        )


async def main_menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await menu_command(update, context)
    # Earlier menu aliases also have legacy handlers in subsequent groups.
    raise ApplicationHandlerStop


async def maintenance_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    del context
    level, _ = await asyncio.to_thread(_user_level, update.effective_user.id if update.effective_user else None)
    if level != "admin" or update.effective_chat.type != ChatType.PRIVATE:
        await update.effective_message.reply_text("Maintenance is available to the administrator in the private bot chat.")
        return
    await update.effective_message.reply_text(
        "⚙️ <b>MAINTENANCE</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=_category_keyboard(level, "admin"),
    )


async def duty_roster_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_message or not update.effective_chat:
        return
    if update.effective_chat.type != ChatType.PRIVATE:
        await update.effective_message.reply_text("Open /dutyroster in your private bot chat.")
        return
    level, _ = await asyncio.to_thread(_user_level, update.effective_user.id if update.effective_user else None)
    if ROLE_RANK.get(level, -1) < ROLE_RANK["staff"]:
        await update.effective_message.reply_text("The duty roster is available to linked staff.")
        return
    await update.effective_message.reply_text(render_winter_duty_roster(" ".join(context.args or [])))


def register_command_centre(app) -> None:
    app.add_handler(CommandHandler("dutyroster", duty_roster_command), group=-20)
    app.add_handler(CommandHandler(["start", "home", "office", "menu", "command"], main_menu_command), group=-20)
    app.add_handler(CommandHandler(["commands", "help"], command_directory), group=-20)
    app.add_handler(CommandHandler("admin", maintenance_command), group=-20)
    app.add_handler(CommandHandler("schedule", schedule_status), group=-20)
    app.add_handler(CallbackQueryHandler(command_centre_callback, pattern=r"^cc:"), group=-20)
