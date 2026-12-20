# Database startup

The bot applies the core PostgreSQL schema through
`database.schema.apply_database_schema(conn)` before registering its handlers.
The shared startup connection stays open for existing bot code. Standalone
callers can use `database.initialize_database()`, which closes its own connection.

The core setup retains the previous table, column, index, seed, and commit
sequence. Feature-specific setup and historical SQL files are separate. The
bot still runs its existing client mirror backfill after core setup.

Before replacing startup setup with versioned migrations, record the existing
production schema using read-only access, test the proposed baseline on both
an empty database and a restored copy, and verify that the baseline can be
applied twice. Table retirement requires separate evidence of usage and a
tested restore. This change does not retire any tables.
