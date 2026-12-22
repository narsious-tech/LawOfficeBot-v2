import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from commands import work_hub
from services.access_policy import required_level_for_command


class WorkHubTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.message = SimpleNamespace(reply_text=AsyncMock())
        self.update = SimpleNamespace(effective_message=self.message,
                                      effective_user=SimpleNamespace(id=10),
                                      effective_chat=SimpleNamespace(type="private"))

    async def run_command(self, role, args):
        with patch.object(work_hub, "resolve_identity", return_value=SimpleNamespace(level=role)):
            await work_hub.work_command(self.update, SimpleNamespace(args=args))

    async def test_staff_default_is_personal_and_cannot_open_office_queue(self):
        self.assertEqual(required_level_for_command("work"), "staff")
        self.assertEqual(required_level_for_command("works"), "supervisor")
        with patch.object(work_hub, "_show_pending", new_callable=AsyncMock) as display:
            await self.run_command("staff", [])
            display.assert_awaited_once_with(self.message, 10, "mine", 1)
            for args in (["office"], ["unassigned"], ["assign", "Preet", "1"], ["review"], ["staff", "Preet"], ["1"]):
                await self.run_command("staff", args)
            self.assertEqual(display.await_count, 1)

    async def test_supervisor_can_page_office_queue(self):
        with patch.object(work_hub, "_show_pending", new_callable=AsyncMock) as display:
            await self.run_command("supervisor", ["office", "2"])
            display.assert_awaited_once_with(self.message, 10, "office", 2)

    async def test_group_view_never_loads_work(self):
        self.update.effective_chat.type = "group"
        with patch.object(work_hub, "_show_pending", new_callable=AsyncMock) as display:
            await self.run_command("admin", ["office"])
            display.assert_not_awaited()
        self.assertIn("private chat", self.message.reply_text.await_args.args[0])

    async def test_one_list_uses_existing_actions_for_both_sources(self):
        row = dict(id=51, assigned_to="Happy", deadline=None, due_at=None,
                   source_type=None, overlap=False)
        rows = [
            dict(row, kind="task", case_number="CS/1/2026", title="Draft reply"),
            dict(row, kind="case", case_number="CS/2/2026", title="Prepare papers"),
        ]
        with patch.object(work_hub, "_load_pending", return_value=rows):
            await work_hub._show_pending(self.message, 10, "mine", 1)
        reply = self.message.reply_text.await_args
        self.assertEqual(reply.args[0].count("Draft reply"), 1)
        self.assertIn("Prepare papers", reply.args[0])
        self.assertEqual(
            [row[0].callback_data for row in reply.kwargs["reply_markup"].inline_keyboard],
            ["taskdetails:51", "s13:complete:51"],
        )
