"""Job store facade.

- `DATABASE_URL` set (docker-compose does this) -> Postgres (backend/db_postgres.py)
- otherwise -> zero-setup SQLite file (backend/db_sqlite.py)

Both implementations expose the same six functions, so routes/worker code
never cares which one is active.
"""
from __future__ import annotations

from backend.config import DATABASE_URL

if DATABASE_URL:
    from backend.db_postgres import (
        claim_next_job,
        create_job,
        get_job,
        init_db,
        list_jobs,
        update_job,
    )
else:
    from backend.db_sqlite import (
        claim_next_job,
        create_job,
        get_job,
        init_db,
        list_jobs,
        update_job,
    )

__all__ = [
    "init_db",
    "create_job",
    "get_job",
    "list_jobs",
    "update_job",
    "claim_next_job",
]
