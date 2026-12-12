from database.db import ensure_schema
from database.seed_campaigns import seed_campaigns

if __name__ == "__main__":
    ensure_schema()
    campaign_count, task_type_count = seed_campaigns()
    print(
        f"Database initialized with {campaign_count} campaigns "
        f"and {task_type_count} task-type assignments."
    )
