"""Add campaign creator metadata and query indexes.

Existing campaign rows are intentionally preserved. Historical rows keep
``NULL`` creator fields because their original provenance is unknown; new
campaigns populate both columns through the data access layer.
"""

VERSION = "004_campaign_audit_and_indexes"
DESCRIPTION = "Add campaign creator metadata and campaign query indexes"

AUDIT_COLUMNS = (
    ("created_at", "TEXT"),
    ("created_by", "TEXT"),
)


def _table_columns(conn, table):
    return {
        row[1]
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }


def upgrade(conn):
    columns = _table_columns(conn, "campaigns")
    if not columns:
        raise RuntimeError("campaigns table must exist before applying audit fields")

    for column, definition in AUDIT_COLUMNS:
        if column not in columns:
            conn.execute(
                f"ALTER TABLE campaigns ADD COLUMN {column} {definition}"
            )

    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_campaigns_publication_position
        ON campaigns (is_published, position)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_campaign_task_types_task_type
        ON campaign_task_types (task_type, campaign_id)
    """)


def downgrade(conn):
    conn.execute("DROP INDEX IF EXISTS idx_campaigns_publication_position")
    conn.execute("DROP INDEX IF EXISTS idx_campaign_task_types_task_type")

    columns = _table_columns(conn, "campaigns")
    for column, _definition in AUDIT_COLUMNS:
        if column in columns:
            conn.execute(
                f"ALTER TABLE campaigns DROP COLUMN {column}"
            )
