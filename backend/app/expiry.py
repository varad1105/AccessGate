import asyncio
import logging

import psycopg

from app.config import get_day_seconds
from app.database import open_app_connection
from app.requests import record_transition_audit_and_events

logger = logging.getLogger(__name__)
EXPIRY_POLL_INTERVAL_SECONDS = 1.0


def expire_due_requests(db: psycopg.Connection) -> int:
    # Read DAY_SECONDS so invalid configuration surfaces immediately.
    get_day_seconds()

    with db.transaction():
        # The status = 'approved' guard ensures concurrent backend instances cannot double-expire.
        expired_rows = db.execute(
            """
            UPDATE access_requests
            SET status = 'expired',
                version = version + 1
            WHERE status = 'approved' AND expires_at <= now()
            RETURNING id::text AS id, dataset_id, consumer_id, requested_days, granted_days
            """
        ).fetchall()

        for row in expired_rows:
            record_transition_audit_and_events(
                db,
                request_id=row["id"],
                dataset_id=row["dataset_id"],
                consumer_id=row["consumer_id"],
                actor_id=None,
                actor_label="system",
                from_state="approved",
                to_state="expired",
                reason="Access grant expired",
                requested_days=row["requested_days"],
                granted_days=row["granted_days"],
                event_type="request.expired",
            )

    return len(expired_rows)


def run_expiry_pass() -> int:
    with open_app_connection() as conn:
        return expire_due_requests(conn)


async def run_expiry_loop(
    stop_event: asyncio.Event,
    interval_seconds: float = EXPIRY_POLL_INTERVAL_SECONDS,
) -> None:
    while not stop_event.is_set():
        try:
            await asyncio.to_thread(run_expiry_pass)
        except Exception:
            logger.exception("Error while expiring due access requests")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except TimeoutError:
            pass
