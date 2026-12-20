import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from telegram.ext import ApplicationHandlerStop
from commands import command_centre as menu


class MenuTests(unittest.IsolatedAsyncioTestCase):
    async def test_aliases_stop_legacy_home_handlers(self):
        app = SimpleNamespace(add_handler=lambda handler, group: handlers.append(handler))
        handlers = []
        menu.register_command_centre(app)
        aliases = {"start", "home", "office", "menu"}
        matcher = next(handler for handler in handlers if aliases <= handler.commands)
        with patch.object(menu, "menu_command", new_callable=AsyncMock) as reply:
            with self.assertRaises(ApplicationHandlerStop):
                await matcher.callback(None, None)
            reply.assert_awaited_once()

    async def test_unlinked_staff_see_only_linking_guidance(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(effective_message=message, effective_user=None)
        await menu.menu_command(update, None)
        self.assertIn("link your staff account", message.reply_text.call_args.args[0])
        self.assertIsNone(message.reply_text.call_args.kwargs["reply_markup"])

    async def test_forwarded_maintenance_button_cannot_run_tools(self):
        query = SimpleNamespace(data="cc:i:emailtest", answer=AsyncMock(), message=SimpleNamespace(reply_text=AsyncMock()))
        update = SimpleNamespace(callback_query=query, effective_user=None, effective_chat=SimpleNamespace(type="private"))
        with patch.object(menu, "_invoke_registered_command", new_callable=AsyncMock) as dispatch:
            await menu.command_centre_callback(update, None)
        dispatch.assert_not_awaited()

    async def test_admin_cannot_open_maintenance_in_group(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(effective_message=message, effective_user=None, effective_chat=SimpleNamespace(type="group"))
        with patch.object(menu, "_user_level", return_value=("admin", "Ajay")):
            await menu.maintenance_command(update, None)
        self.assertIn("private bot chat", message.reply_text.call_args.args[0])
