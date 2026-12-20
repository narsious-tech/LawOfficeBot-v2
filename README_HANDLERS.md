# Telegram handler registration

The production bot calls `register_handlers(app, globals())` from `bot.py`.
The registrations live in `handlers.py`. The callback namespace keeps the
registry independent of the bot's startup, so it does not import the bot,
start polling, or open a database connection.

The order of registrations and the handler groups matter: they determine
which callback sees an update first. Keep the activity log and access checks
ahead of the menus and feature handlers. Keep older command aliases behind
the main navigation for compatibility. Register new commands here or in the
feature registrar called here, rather than adding a second startup registry
to `bot.py`.
