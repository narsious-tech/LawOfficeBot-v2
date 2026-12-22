"""Register the production Telegram handlers in their original dispatch order."""

from collections.abc import Mapping
from typing import Any

from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ConversationHandler,
    MessageHandler,
    filters,
)


class HandlerRegistrationError(RuntimeError):
    """A handler callback or conversation state is unavailable."""


def register_handlers(app: Application, namespace: Mapping[str, Any]) -> None:
    """Register handlers using the bot's existing callbacks and state IDs."""

    def get(name: str):
        value = namespace.get(name)
        if value is None:
            raise HandlerRegistrationError(f"Missing Telegram handler dependency: {name}")
        return value

    def add_commands(*commands: tuple[str, str]) -> None:
        for command, callback in commands:
            app.add_handler(CommandHandler(command, get(callback)))

    # Activity logging and authorization precede the command menus.
    get("register_staff_activity_handlers")(app)

    get("register_access_control")(app)

    get("register_command_centre")(app)

    get("register_case_handlers")(app)

    communication_handler = get("build_communication_conversation_handler")()

    app.add_handler(communication_handler)

    app.add_handler(CallbackQueryHandler(get("communication_callback"), pattern='^comm:'))

    add_commands(
        ("missingmobiles", "missingmobiles"),
        ("pendingclientverification", "pendingclientverification"),
        ("confirmclientdetails", "confirmclientdetails"),
        ("clientchanges", "clientchanges"),
        ("messagehistory", "messagehistory"),
        ("refreshofficeprofile", "refreshofficeprofile"),
    )

    upload_handler = ConversationHandler(
        entry_points=[
            CommandHandler('upload', get("upload_start")),
            CallbackQueryHandler(get("upload_category_callback"), pattern='^docupload:'),
        ],
        states={
            get("WAITING_FILE"): [MessageHandler(filters.Document.ALL | filters.PHOTO, get("upload_file"))],
            get("CONFIRM_DUPLICATE_UPLOAD"): [CallbackQueryHandler(get("duplicate_upload_callback"), pattern='^duplicate_upload:')],
        },
        fallbacks=[
            CommandHandler('cancel', get("cancel_upload")),
        ],
        allow_reentry=True,
    )

    conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler('newcase', get("newcase")),
        ],
        states={
            get("CLIENT"): [MessageHandler(filters.TEXT & ~filters.COMMAND, get("client"))],
            get("MOBILE"): [MessageHandler(filters.TEXT & ~filters.COMMAND, get("mobile"))],
            get("ADVOCATEFOR"): [MessageHandler(filters.TEXT & ~filters.COMMAND, get("advocate_for"))],
            get("CLIENTTYPE"): [MessageHandler(filters.TEXT & ~filters.COMMAND, get("client_type_input"))],
            get("TITLEPETITIONER"): [MessageHandler(filters.TEXT & ~filters.COMMAND, get("title_petitioner"))],
            get("TITLERESPONDENT"): [MessageHandler(filters.TEXT & ~filters.COMMAND, get("title_respondent"))],
            get("CASETYPE"): [MessageHandler(filters.TEXT & ~filters.COMMAND, get("case_type"))],
            get("COURT"): [MessageHandler(filters.TEXT & ~filters.COMMAND, get("court"))],
            get("JUDGE"): [MessageHandler(filters.TEXT & ~filters.COMMAND, get("judge"))],
            get("OPPOSITE"): [MessageHandler(filters.TEXT & ~filters.COMMAND, get("opposite"))],
            get("HEARING"): [MessageHandler(filters.TEXT & ~filters.COMMAND, get("hearing"))],
            get("FEE"): [MessageHandler(filters.TEXT & ~filters.COMMAND, get("fee"))],
            get("ADVANCE"): [MessageHandler(filters.TEXT & ~filters.COMMAND, get("advance"))],
            get("CONFIRM"): [MessageHandler(filters.TEXT & ~filters.COMMAND, get("confirm_newcase"))],
        },
        fallbacks=[
            CommandHandler('cancel', get("cancel")),
            CommandHandler('findcase', get("findcase")),
        ],
    )

    app.add_handler(conv_handler)

    app.add_handler(CommandHandler("testad", get("test_ad")))

    app.add_handler(get("build_ai_handler")())

    add_commands(
        ("start", "office"),
        ("office", "office"),
        ("home", "office"),
        ("mywork", "mywork_menu"),
        ("supervisor", "supervisor_menu"),
    )

    app.add_handler(CallbackQueryHandler(get("los_callback"), pattern='^los:'))

    add_commands(
        ("findcase", "findcase"),
        ("synccases", "synccases"),
        ("case", "case"),
        ("pendingcases", "pendingcases"),
        ("todayhearings", "todayhearings"),
        ("livehearings", "livehearings"),
    )

    app.add_handler(get("hearing_completion_handler")())

    app.add_handler(CallbackQueryHandler(get("live_hearing_callback"), pattern='^lhc:'))

    add_commands(
        ("tomorrowcause", "tomorrowcause"),
        ("heavydates", "heavydates"),
        ("heavydate", "heavydate"),
        ("explore", "explore"),
        ("attendance", "attendance"),
        ("approveattendance", "approve_attendance"),
        ("linkstaff", "linkstaff"),
        ("linkedstaff", "linkedstaff"),
        ("delinkstaff", "delinkstaff"),
        ("setstaffprofile", "setstaffprofile"),
        ("checkin", "checkin"),
        ("checkout", "checkout"),
        ("testweb", "test_web"),
        ("pendingfees", "pendingfees"),
        ("searchcase", "searchcase"),
        ("balance", "balance"),
        ("addpayment", "addpayment"),
        ("closecase", "closecase"),
        ("addnote", "addnote"),
        ("pendingtasks", "pendingtasks"),
        ("assignresponsibility", "assignresponsibility"),
        ("mychatid", "mychatid"),
        ("testcausejob", "test_cause_job"),
        ("caseworkspace", "caseworkspace13"),
        ("workboard", "workboard"),
        ("myworks", "myworks"),
        ("workcontrol", "workcontrol"),
        ("reconcileassignments", "reconcileassignments"),
    )

    app.add_handler(CallbackQueryHandler(get("workspace13_callback"), pattern='^s13:'))

    from commands.ad_work_repair import register_ad_work_repair_handlers
    register_ad_work_repair_handlers(app)

    add_commands(
        ("works", "works"),
        ("work", "work"),
        ("completework", "completework"),
        ("assignwork", "assignwork"),
        ("mytasks", "mytasks"),
        ("tasks", "mytasks"),
        ("task", "mytasks"),
        ("stafftasks", "stafftasks"),
        ("completetask", "completetask"),
        ("testpendingsummary", "test_pending_summary"),
        ("assigntask", "assigntask"),
        ("teststafflogin", "teststafflogin"),
        ("testcompletedsummary", "test_completed_summary"),
        ("testdeadlinealert", "test_deadline_alert"),
        ("testmanualdeadline", "test_manual_deadline_reminder"),
    )

    app.add_handler(upload_handler)

    add_commands(
        ("casefolder", "casefolder"),
        ("casefiles", "casefiles"),
        ("files", "files"),
        ("latestfiles", "latestfiles"),
        ("sharecasefolder", "sharecasefolder"),
        ("filehistory", "filehistory"),
        ("openfile", "openfile"),
        ("findfile", "findfile"),
        ("docsearch", "docsearch"),
        ("testadwebcreatecase", "test_ad_web_create_case"),
        ("testadrealcase", "test_ad_web_create_real_case"),
        ("debugcasejson", "debugcasejson"),
        ("syncreport", "syncreport"),
        ("attendanceapp", "attendanceapp"),
        ("emailalertstatus", "email_alert_status"),
        ("testemailalerts", "test_email_alerts"),
    )

    app.add_handler(CallbackQueryHandler(get("email_alert_callback"), pattern='^emack:'))

    add_commands(
        ("syncattendancetoday", "sync_today_attendance_sessions"),
        ("whoinoffice", "whoinoffice"),
        ("attendancetoday", "attendancetoday"),
        ("staffattendance", "staffattendance"),
        ("testforgotcheckout", "test_forgot_checkout"),
        ("testattendancesummary", "test_attendance_summary"),
        ("taskdetails", "taskdetails"),
        ("taskhistory", "taskhistory"),
        ("morningdashboard", "morningdashboard"),
    )

    app.add_handler(CallbackQueryHandler(get("morning_dashboard_callback"), pattern='^mcc:'))

    add_commands(
        ("teststaffbriefs", "test_staff_morning_briefs"),
        ("teststaffclosing", "test_staff_evening_accountability"),
    )

    app.add_handler(CallbackQueryHandler(get("task_button_callback"), pattern='^(taskdetails|completetask|confirmcomplete|cancelcomplete):\\d+$'))

    add_commands(
        ("reassigntask", "reassign_task"),
        ("reassignhistory", "reassign_history"),
        ("reopentask", "reopen_task"),
        ("reopenhistory", "reopen_history"),
        ("setpriority", "set_task_priority"),
        ("casecolumns", "show_case_columns"),
        ("clienttimeline", "clienttimeline"),
        ("synctimeline", "synctimeline"),
        ("addtimeline", "addtimeline"),
        ("generatehearingreminders", "generatehearingreminders"),
        ("hearingqueue", "hearingqueue"),
        ("hearingpreview", "hearingpreview"),
    )

    app.add_handler(CallbackQueryHandler(get("hearing_automation_callback"), pattern='^hear:'))

    add_commands(
        ("synccasesv2", "synccasesv2"),
        ("inspectadcase", "inspectadcase"),
        ("inspectadclient", "inspectadclient"),
        ("synccasesv3", "synccasesv3"),
        ("missingmobilesreport", "missingmobilesreport"),
        ("repairmobiles", "repairmobiles"),
        ("mobileaudit", "mobileaudit"),
        ("mobileupdatequeue", "mobileupdatequeue"),
        ("mobileupdatequeuesummary", "mobileupdatequeuesummary"),
        ("nextdateslist", "nextdateslist"),
        ("eveningdashboard", "eveningdashboard"),
        ("printablecauselist", "printablecauselist"),
        ("filesready", "filesready"),
    )

    app.add_handler(get("build_judge_leave_handler")())

    add_commands(
        ("mydashboard", "mydashboard"),
        ("officestatus", "officestatus"),
        ("readiness", "readiness"),
        ("morningreadiness", "morningreadiness"),
        ("myfilesstatus", "myfilesstatus"),
    )

    app.add_handler(CallbackQueryHandler(get("physical_file_status_callback"), pattern='^pfs:'))

    app.add_handler(CallbackQueryHandler(get("evening_file_checkin_callback"), pattern='^efd:'))

    app.add_handler(CallbackQueryHandler(get("evening_file_selection_callback"), pattern='^efs:'))

    get("register_ledger_handlers")(app)

    get("register_loan_ledger_handlers")(app)

    get("register_whatsapp_handlers")(app)

    get("register_whatsapp_client_registry_handlers")(app)

    get("register_whatsapp_case_notification_handlers")(app)

    get("register_ecourts_handlers")(app)

    get("register_ejagriti_handlers")(app)
