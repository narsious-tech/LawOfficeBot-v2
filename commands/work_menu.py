"""Compatibility routes for older Work buttons."""
from __future__ import annotations

from commands.work_hub import work_command


async def _open_work(update, context, args):
    original_args = context.args
    try:
        context.args = args
        await work_command(update, context)
    finally:
        context.args = original_args


async def work_menu(update, context):
    await _open_work(update, context, [])


async def work_menu_callback(update, context):
    query = update.callback_query
    if not query:
        return
    await query.answer()
    action = (query.data or "").partition(":")[2]
    aliases = {"pending": "unassigned", "refresh": "unassigned",
               "completed": "completed", "mytasks": "mine", "help": "help"}
    await _open_work(update, context, [aliases.get(action, "help")])
