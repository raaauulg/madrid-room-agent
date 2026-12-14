"""Standalone wrapper script to populate sanitized demo data in data/madrid_rooms.db."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.demo_seed import seed_demo_database


def main() -> int:
    """Seed the local SQLite database with reset=True and print the resulting summary."""
    summary = seed_demo_database(reset=True)
    print(
        f"[seed_demo_data] Demo seeded (run_id={summary['run_id']}): "
        f"total={summary['total_listings']}, evaluated={summary['evaluated_count']}, "
        f"visible={summary['visible_listings']}, sent={summary['messages_sent']}, "
        f"pending_1click={summary['pending_1click']}, favorites={summary['favorites']}, "
        f"replies={summary['replies']}, events={summary['events_logged']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
