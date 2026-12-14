"""Thread-safe SQLite persistence for room listings, night runs, and event logs."""

import hashlib
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.core.config import DATA_DIR
from src.core.models import DeepEvaluation, RoomListing, TriageResult

_DB_LOCK = threading.Lock()
_DB_INSTANCE: "Database | None" = None

_NIGHT_RUN_COLUMNS = frozenset(
    {
        "started_at",
        "finished_at",
        "status",
        "current_phase",
        "total_scraped",
        "new_listings",
        "passed_hard_filter",
        "passed_triage",
        "deep_evaluated",
        "messages_sent",
        "messages_pending_1click",
        "captcha_paused",
        "last_error",
    }
)


def _utc_now_iso() -> str:
    """Return current UTC timestamp formatted as ISO-8601."""
    return datetime.now(timezone.utc).isoformat()


def _compute_fingerprint(zone: str, price_eur: int, description: str) -> str:
    """Compute SHA-256 fingerprint for deduplicating re-uploaded ads with descriptions."""
    desc_prefix = description[:160].lower().strip()
    if not desc_prefix:
        return ""
    norm_zone = " ".join(zone.lower().split())
    payload = f"{norm_zone}|{price_eur}|{desc_prefix}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _decode_json_list(raw: str | None) -> list[str]:
    """Safely decode a JSON array column into a Python list of strings."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
    except (json.JSONDecodeError, TypeError):
        pass
    return []


def _to_nullable_bool(val: int | None) -> bool | None:
    """Convert SQLite nullable integer flag to Python bool or None."""
    if val is None:
        return None
    return bool(val)


class Database:
    """Thread-safe SQLite repository for listings, night runs, and events."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else DATA_DIR / "madrid_rooms.db"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            timeout=30.0,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._init_schema()

    def _init_schema(self) -> None:
        """Create tables and indexes if they do not already exist."""
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS listings (
                id TEXT PRIMARY KEY,
                portal TEXT DEFAULT 'idealista',
                external_id TEXT DEFAULT '',
                url TEXT NOT NULL,
                title TEXT DEFAULT '',
                price_eur INTEGER DEFAULT 0,
                zone TEXT DEFAULT '',
                address TEXT DEFAULT '',
                size_m2 REAL,
                num_rooms INTEGER,
                floor TEXT DEFAULT '',
                exterior INTEGER,
                description TEXT DEFAULT '',
                photo_urls_json TEXT DEFAULT '[]',
                contact_phone TEXT DEFAULT '',
                advertiser_name TEXT DEFAULT '',
                advertiser_type TEXT DEFAULT '',
                raw_attributes_json TEXT DEFAULT '[]',
                published_text TEXT DEFAULT '',
                discovered_at TEXT DEFAULT '',
                details_enriched INTEGER DEFAULT 0,
                fingerprint TEXT DEFAULT '',
                hard_filter_passed INTEGER,
                hard_filter_reason TEXT DEFAULT '',
                triage_passed INTEGER,
                triage_score INTEGER,
                estimated_bills_eur INTEGER,
                real_total_eur INTEGER,
                has_agency_fee INTEGER,
                compatible_profile INTEGER DEFAULT 1,
                triage_reason TEXT DEFAULT '',
                deep_evaluated INTEGER DEFAULT 0,
                deep_score INTEGER DEFAULT 0,
                price_value_score INTEGER DEFAULT 0,
                location_score INTEGER DEFAULT 0,
                room_quality_score INTEGER DEFAULT 0,
                vibe_score INTEGER DEFAULT 0,
                estimated_total_eur INTEGER DEFAULT 0,
                pros_json TEXT DEFAULT '[]',
                cons_json TEXT DEFAULT '[]',
                vision_tags_json TEXT DEFAULT '[]',
                ai_summary TEXT DEFAULT '',
                recommended_action TEXT DEFAULT '',
                draft_message TEXT DEFAULT '',
                message_status TEXT DEFAULT 'not_queued',
                message_error TEXT DEFAULT '',
                sent_at TEXT,
                run_id TEXT DEFAULT '',
                is_favorite INTEGER DEFAULT 0,
                is_discarded INTEGER DEFAULT 0,
                got_reply INTEGER DEFAULT 0,
                updated_at TEXT DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_listings_fingerprint
                ON listings (fingerprint);
            CREATE INDEX IF NOT EXISTS idx_listings_message_status
                ON listings (message_status);
            CREATE INDEX IF NOT EXISTS idx_listings_deep_score
                ON listings (deep_score DESC);
            CREATE INDEX IF NOT EXISTS idx_listings_triage
                ON listings (hard_filter_passed, triage_passed, deep_evaluated);

            CREATE TABLE IF NOT EXISTS night_runs (
                run_id TEXT PRIMARY KEY,
                started_at TEXT,
                finished_at TEXT,
                status TEXT,
                current_phase TEXT,
                total_scraped INTEGER DEFAULT 0,
                new_listings INTEGER DEFAULT 0,
                passed_hard_filter INTEGER DEFAULT 0,
                passed_triage INTEGER DEFAULT 0,
                deep_evaluated INTEGER DEFAULT 0,
                messages_sent INTEGER DEFAULT 0,
                messages_pending_1click INTEGER DEFAULT 0,
                captcha_paused INTEGER DEFAULT 0,
                last_error TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS events_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                run_id TEXT,
                level TEXT,
                phase TEXT,
                message TEXT
            );
            """
        )
        self._conn.commit()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()

    def _row_to_room_listing(self, row: sqlite3.Row) -> RoomListing:
        """Convert a database row to a RoomListing Pydantic model."""
        return RoomListing(
            id=row["id"],
            portal=row["portal"] or "idealista",
            external_id=row["external_id"] or "",
            url=row["url"],
            title=row["title"] or "",
            price_eur=row["price_eur"] or 0,
            zone=row["zone"] or "",
            address=row["address"] or "",
            size_m2=row["size_m2"],
            num_rooms=row["num_rooms"],
            floor=row["floor"] or "",
            exterior=_to_nullable_bool(row["exterior"]),
            description=row["description"] or "",
            photo_urls=_decode_json_list(row["photo_urls_json"]),
            contact_phone=row["contact_phone"] or "",
            advertiser_name=row["advertiser_name"] or "",
            advertiser_type=row["advertiser_type"] or "",
            raw_attributes=_decode_json_list(row["raw_attributes_json"]),
            published_text=row["published_text"] or "",
            discovered_at=row["discovered_at"] or "",
            details_enriched=bool(row["details_enriched"]),
        )

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        """Convert a database row to a JSON-friendly dictionary with decoded lists."""
        data = dict(row)
        data["photo_urls"] = _decode_json_list(data.pop("photo_urls_json", None))
        data["raw_attributes"] = _decode_json_list(data.pop("raw_attributes_json", None))
        data["pros"] = _decode_json_list(data.pop("pros_json", None))
        data["cons"] = _decode_json_list(data.pop("cons_json", None))
        data["vision_tags"] = _decode_json_list(data.pop("vision_tags_json", None))

        data["exterior"] = _to_nullable_bool(data.get("exterior"))
        data["hard_filter_passed"] = _to_nullable_bool(data.get("hard_filter_passed"))
        data["triage_passed"] = _to_nullable_bool(data.get("triage_passed"))
        data["has_agency_fee"] = _to_nullable_bool(data.get("has_agency_fee"))
        data["compatible_profile"] = _to_nullable_bool(data.get("compatible_profile"))

        for bool_col in (
            "details_enriched",
            "deep_evaluated",
            "is_favorite",
            "is_discarded",
            "got_reply",
        ):
            data[bool_col] = bool(data.get(bool_col))
        return data

    def _enrich_existing_row(self, existing: sqlite3.Row, listing: RoomListing) -> None:
        """Merge non-empty incoming fields into an existing row without touching evaluation/message state."""
        updates: dict[str, Any] = {}

        for field in (
            "external_id",
            "title",
            "zone",
            "address",
            "floor",
            "contact_phone",
            "advertiser_name",
            "advertiser_type",
            "published_text",
        ):
            incoming = getattr(listing, field)
            if incoming and not (existing[field] or ""):
                updates[field] = incoming

        if listing.price_eur > 0 and not existing["price_eur"]:
            updates["price_eur"] = listing.price_eur
        if listing.size_m2 is not None and existing["size_m2"] is None:
            updates["size_m2"] = listing.size_m2
        if listing.num_rooms is not None and existing["num_rooms"] is None:
            updates["num_rooms"] = listing.num_rooms
        if listing.exterior is not None and existing["exterior"] is None:
            updates["exterior"] = int(listing.exterior)

        existing_desc = existing["description"] or ""
        if listing.description and len(listing.description) > len(existing_desc):
            updates["description"] = listing.description

        existing_photos = _decode_json_list(existing["photo_urls_json"])
        if listing.photo_urls and len(listing.photo_urls) > len(existing_photos):
            updates["photo_urls_json"] = json.dumps(listing.photo_urls, ensure_ascii=False)

        existing_attrs = _decode_json_list(existing["raw_attributes_json"])
        if listing.raw_attributes and len(listing.raw_attributes) > len(existing_attrs):
            updates["raw_attributes_json"] = json.dumps(
                listing.raw_attributes, ensure_ascii=False
            )

        if listing.details_enriched and not existing["details_enriched"]:
            updates["details_enriched"] = 1

        new_zone = updates.get("zone", existing["zone"] or "")
        new_price = updates.get("price_eur", existing["price_eur"] or 0)
        new_desc = updates.get("description", existing_desc)
        fp = _compute_fingerprint(new_zone, new_price, new_desc)
        if fp and fp != (existing["fingerprint"] or ""):
            updates["fingerprint"] = fp

        if not updates:
            return

        updates["updated_at"] = _utc_now_iso()
        set_clause = ", ".join(f"{col} = ?" for col in updates)
        params = list(updates.values()) + [existing["id"]]
        self._conn.execute(f"UPDATE listings SET {set_clause} WHERE id = ?", params)

    def upsert_listing(self, listing: RoomListing, run_id: str = "") -> bool:
        """Insert a new listing or enrich an existing one; return True if newly inserted."""
        now = _utc_now_iso()
        discovered_at = listing.discovered_at or now
        fingerprint = _compute_fingerprint(listing.zone, listing.price_eur, listing.description)

        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM listings WHERE id = ?", (listing.id,)
            ).fetchone()

            if existing is None and fingerprint:
                existing = self._conn.execute(
                    "SELECT * FROM listings WHERE fingerprint = ? LIMIT 1",
                    (fingerprint,),
                ).fetchone()

            if existing is not None:
                self._enrich_existing_row(existing, listing)
                self._conn.commit()
                return False

            self._conn.execute(
                """
                INSERT INTO listings (
                    id, portal, external_id, url, title, price_eur, zone, address,
                    size_m2, num_rooms, floor, exterior, description, photo_urls_json,
                    contact_phone, advertiser_name, advertiser_type, raw_attributes_json,
                    published_text, discovered_at, details_enriched, fingerprint,
                    run_id, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    listing.id,
                    listing.portal,
                    listing.external_id,
                    listing.url,
                    listing.title,
                    listing.price_eur,
                    listing.zone,
                    listing.address,
                    listing.size_m2,
                    listing.num_rooms,
                    listing.floor,
                    None if listing.exterior is None else int(listing.exterior),
                    listing.description,
                    json.dumps(listing.photo_urls, ensure_ascii=False),
                    listing.contact_phone,
                    listing.advertiser_name,
                    listing.advertiser_type,
                    json.dumps(listing.raw_attributes, ensure_ascii=False),
                    listing.published_text,
                    discovered_at,
                    int(listing.details_enriched),
                    fingerprint,
                    run_id,
                    now,
                ),
            )
            self._conn.commit()
            return True

    def mark_hard_filter(self, listing_id: str, passed: bool, reason: str = "") -> None:
        """Record the deterministic hard-filter result for a listing."""
        with self._lock:
            self._conn.execute(
                """
                UPDATE listings
                SET hard_filter_passed = ?, hard_filter_reason = ?, updated_at = ?
                WHERE id = ?
                """,
                (int(passed), reason, _utc_now_iso(), listing_id),
            )
            self._conn.commit()

    def update_triage(self, listing_id: str, triage: TriageResult) -> None:
        """Persist fast triage results for a listing."""
        with self._lock:
            self._conn.execute(
                """
                UPDATE listings
                SET triage_passed = ?,
                    triage_score = ?,
                    estimated_bills_eur = ?,
                    real_total_eur = ?,
                    has_agency_fee = ?,
                    compatible_profile = ?,
                    triage_reason = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    int(triage.passed),
                    triage.triage_score,
                    triage.estimated_bills_eur,
                    triage.real_total_eur,
                    int(triage.has_agency_fee),
                    int(triage.compatible_profile),
                    triage.reject_reason,
                    _utc_now_iso(),
                    listing_id,
                ),
            )
            self._conn.commit()

    def update_listing_details(self, listing: RoomListing) -> None:
        """Update enriched details on an existing listing."""
        now = _utc_now_iso()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM listings WHERE id = ?", (listing.id,)
            ).fetchone()
            if existing is None:
                return

            updates: dict[str, Any] = {
                "details_enriched": 1 if listing.details_enriched else existing["details_enriched"],
                "updated_at": now,
            }
            for field in (
                "title",
                "zone",
                "address",
                "floor",
                "description",
                "contact_phone",
                "advertiser_name",
                "advertiser_type",
                "published_text",
            ):
                val = getattr(listing, field)
                if val:
                    updates[field] = val

            if listing.price_eur > 0:
                updates["price_eur"] = listing.price_eur
            if listing.size_m2 is not None:
                updates["size_m2"] = listing.size_m2
            if listing.num_rooms is not None:
                updates["num_rooms"] = listing.num_rooms
            if listing.exterior is not None:
                updates["exterior"] = int(listing.exterior)
            if listing.photo_urls:
                updates["photo_urls_json"] = json.dumps(listing.photo_urls, ensure_ascii=False)
            if listing.raw_attributes:
                updates["raw_attributes_json"] = json.dumps(
                    listing.raw_attributes, ensure_ascii=False
                )

            fp = _compute_fingerprint(
                updates.get("zone", existing["zone"] or ""),
                updates.get("price_eur", existing["price_eur"] or 0),
                updates.get("description", existing["description"] or ""),
            )
            if fp:
                updates["fingerprint"] = fp

            set_clause = ", ".join(f"{col} = ?" for col in updates)
            params = list(updates.values()) + [listing.id]
            self._conn.execute(f"UPDATE listings SET {set_clause} WHERE id = ?", params)
            self._conn.commit()

    def update_evaluation(self, listing_id: str, evaluation: DeepEvaluation) -> None:
        """Persist multimodal deep evaluation scores and breakdown."""
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                UPDATE listings
                SET deep_evaluated = 1,
                    deep_score = ?,
                    price_value_score = ?,
                    location_score = ?,
                    room_quality_score = ?,
                    vibe_score = ?,
                    estimated_total_eur = ?,
                    real_total_eur = CASE
                        WHEN ? > 0 THEN ?
                        ELSE real_total_eur
                    END,
                    pros_json = ?,
                    cons_json = ?,
                    vision_tags_json = ?,
                    ai_summary = ?,
                    recommended_action = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    evaluation.score,
                    evaluation.price_value_score,
                    evaluation.location_score,
                    evaluation.room_quality_score,
                    evaluation.vibe_score,
                    evaluation.estimated_total_eur,
                    evaluation.estimated_total_eur,
                    evaluation.estimated_total_eur,
                    json.dumps(evaluation.pros, ensure_ascii=False),
                    json.dumps(evaluation.cons, ensure_ascii=False),
                    json.dumps(evaluation.vision_tags, ensure_ascii=False),
                    evaluation.summary,
                    evaluation.recommended_action,
                    now,
                    listing_id,
                ),
            )
            self._conn.commit()

    def update_draft_message(
        self, listing_id: str, message: str, queue_for_send: bool = True
    ) -> None:
        """Save drafted outreach message and queue for sending unless already sent/replied."""
        now = _utc_now_iso()
        with self._lock:
            row = self._conn.execute(
                "SELECT message_status FROM listings WHERE id = ?", (listing_id,)
            ).fetchone()
            if row is None:
                return

            current_status = row["message_status"] or "not_queued"
            if queue_for_send and current_status not in ("sent", "replied"):
                self._conn.execute(
                    """
                    UPDATE listings
                    SET draft_message = ?, message_status = 'queued', updated_at = ?
                    WHERE id = ?
                    """,
                    (message, now, listing_id),
                )
            else:
                self._conn.execute(
                    """
                    UPDATE listings
                    SET draft_message = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (message, now, listing_id),
                )
            self._conn.commit()

    def update_message_status(
        self,
        listing_id: str,
        status: str,
        error: str = "",
        sent_at: str | None = None,
    ) -> None:
        """Update outreach delivery status and optional error or sent timestamp."""
        now = _utc_now_iso()
        effective_sent_at = sent_at
        if effective_sent_at is None and status == "sent":
            effective_sent_at = now

        with self._lock:
            if effective_sent_at is not None:
                self._conn.execute(
                    """
                    UPDATE listings
                    SET message_status = ?, message_error = ?, sent_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (status, error, effective_sent_at, now, listing_id),
                )
            else:
                self._conn.execute(
                    """
                    UPDATE listings
                    SET message_status = ?, message_error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (status, error, now, listing_id),
                )
            self._conn.commit()

    def update_user_flags(
        self,
        listing_id: str,
        is_favorite: bool | None = None,
        is_discarded: bool | None = None,
        got_reply: bool | None = None,
        draft_message: str | None = None,
        message_status: str | None = None,
    ) -> None:
        """Update user-editable flags, draft message, or message status from the dashboard."""
        updates: dict[str, Any] = {}
        if is_favorite is not None:
            updates["is_favorite"] = int(is_favorite)
        if is_discarded is not None:
            updates["is_discarded"] = int(is_discarded)
        if got_reply is not None:
            updates["got_reply"] = int(got_reply)
        if draft_message is not None:
            updates["draft_message"] = draft_message
        if message_status is not None:
            updates["message_status"] = message_status

        if not updates:
            return

        updates["updated_at"] = _utc_now_iso()
        set_clause = ", ".join(f"{col} = ?" for col in updates)
        params = list(updates.values()) + [listing_id]
        with self._lock:
            self._conn.execute(f"UPDATE listings SET {set_clause} WHERE id = ?", params)
            self._conn.commit()

    def get_unfiltered_listings(self, limit: int = 2000) -> list[RoomListing]:
        """Return listings awaiting deterministic hard-filter evaluation."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM listings
                WHERE hard_filter_passed IS NULL
                ORDER BY discovered_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [self._row_to_room_listing(row) for row in rows]

    def get_untriaged_listings(self, limit: int = 1500) -> list[RoomListing]:
        """Return listings that passed hard filters and await LLM triage."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM listings
                WHERE hard_filter_passed = 1 AND triage_passed IS NULL
                ORDER BY discovered_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [self._row_to_room_listing(row) for row in rows]

    def get_candidates_for_deep_eval(self, limit: int = 120) -> list[RoomListing]:
        """Return triaged non-discarded candidates ordered by triage score."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM listings
                WHERE triage_passed = 1 AND deep_evaluated = 0 AND is_discarded = 0
                ORDER BY triage_score DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [self._row_to_room_listing(row) for row in rows]

    def get_top_for_drafting(self, min_score: int = 70, limit: int = 50) -> list[dict[str, Any]]:
        """Return top deep-evaluated candidates eligible for message drafting."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM listings
                WHERE deep_evaluated = 1
                  AND deep_score >= ?
                  AND is_discarded = 0
                  AND message_status NOT IN ('sent', 'replied', 'not_sendable', 'failed')
                ORDER BY deep_score DESC
                LIMIT ?
                """,
                (min_score, limit),
            ).fetchall()
            return [self._row_to_dict(row) for row in rows]

    def get_queued_for_sending(self, min_score: int = 70, limit: int = 50) -> list[dict[str, Any]]:
        """Return drafted candidates queued or pending 1-click outreach."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM listings
                WHERE draft_message != ''
                  AND deep_score >= ?
                  AND is_discarded = 0
                  AND message_status IN ('queued', 'pending_1click')
                ORDER BY deep_score DESC
                LIMIT ?
                """,
                (min_score, limit),
            ).fetchall()
            return [self._row_to_dict(row) for row in rows]

    def get_listings(
        self,
        min_score: int = 0,
        status: str | None = None,
        zone: str | None = None,
        portal: str | None = None,
        only_favorites: bool = False,
        include_discarded: bool = False,
        limit: int = 300,
    ) -> list[dict[str, Any]]:
        """Query listings with optional dashboard filters."""
        clauses: list[str] = []
        params: list[Any] = []

        if min_score > 0:
            clauses.append("deep_score >= ?")
            params.append(min_score)
        if status:
            clauses.append("message_status = ?")
            params.append(status)
        if zone:
            clauses.append("LOWER(zone) LIKE ?")
            params.append(f"%{zone.lower()}%")
        if portal:
            clauses.append("LOWER(portal) = ?")
            params.append(portal.lower())
        if only_favorites:
            clauses.append("is_favorite = 1")
        if not include_discarded:
            clauses.append("is_discarded = 0")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)

        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT * FROM listings
                {where_sql}
                ORDER BY deep_score DESC, COALESCE(triage_score, 0) DESC, discovered_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
            return [self._row_to_dict(row) for row in rows]

    def get_listing(self, listing_id: str) -> dict[str, Any] | None:
        """Return a single parsed listing dict by id, or None if not found."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM listings WHERE id = ?", (listing_id,)
            ).fetchone()
            return self._row_to_dict(row) if row is not None else None

    def create_run(self) -> str:
        """Create a new night run record and return its run_id."""
        now_dt = datetime.now(timezone.utc)
        run_id = f"run_{now_dt.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO night_runs (run_id, started_at, status, current_phase)
                VALUES (?, ?, 'running', 'init')
                """,
                (run_id, now_dt.isoformat()),
            )
            self._conn.commit()
        return run_id

    def update_run(self, run_id: str, **fields: Any) -> None:
        """Update allowed progress fields on a night_runs record."""
        if not fields:
            return
        invalid = set(fields) - _NIGHT_RUN_COLUMNS
        if invalid:
            raise ValueError(f"Unsupported night_runs columns: {sorted(invalid)}")

        normalized = {
            k: (int(v) if isinstance(v, bool) else v) for k, v in fields.items()
        }
        set_clause = ", ".join(f"{col} = ?" for col in normalized)
        params = list(normalized.values()) + [run_id]
        with self._lock:
            self._conn.execute(
                f"UPDATE night_runs SET {set_clause} WHERE run_id = ?", params
            )
            self._conn.commit()

    def get_latest_run(self) -> dict[str, Any] | None:
        """Return the most recent night run record, if any."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM night_runs ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            data = dict(row)
            data["captcha_paused"] = bool(data.get("captcha_paused"))
            return data

    def log_event(
        self, level: str, phase: str, message: str, run_id: str = ""
    ) -> None:
        """Append an operational event to events_log."""
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO events_log (timestamp, run_id, level, phase, message)
                VALUES (?, ?, ?, ?, ?)
                """,
                (_utc_now_iso(), run_id, level, phase, message),
            )
            self._conn.commit()

    def get_recent_events(self, limit: int = 80) -> list[dict[str, Any]]:
        """Return the most recent operational events ordered newest-first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM events_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(row) for row in rows]

    def get_kpis(self) -> dict[str, Any]:
        """Compute aggregate KPI metrics and attach latest run info."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS total_listings,
                    SUM(CASE WHEN deep_evaluated = 1 THEN 1 ELSE 0 END) AS evaluated_count,
                    SUM(CASE WHEN deep_evaluated = 1 AND deep_score >= 70 AND is_discarded = 0 THEN 1 ELSE 0 END) AS top_candidates,
                    SUM(CASE WHEN message_status IN ('sent', 'replied') THEN 1 ELSE 0 END) AS messages_sent,
                    SUM(CASE WHEN message_status = 'pending_1click' AND is_discarded = 0 THEN 1 ELSE 0 END) AS pending_1click,
                    SUM(CASE WHEN is_favorite = 1 AND is_discarded = 0 THEN 1 ELSE 0 END) AS favorites,
                    SUM(CASE WHEN got_reply = 1 OR message_status = 'replied' THEN 1 ELSE 0 END) AS replies
                FROM listings
                """
            ).fetchone()
            latest_run = self.get_latest_run()

        return {
            "total_listings": row["total_listings"] or 0,
            "evaluated_count": row["evaluated_count"] or 0,
            "top_candidates": row["top_candidates"] or 0,
            "messages_sent": row["messages_sent"] or 0,
            "pending_1click": row["pending_1click"] or 0,
            "favorites": row["favorites"] or 0,
            "replies": row["replies"] or 0,
            "latest_run": latest_run,
        }

    def get_preference_examples(
        self, max_favorites: int = 8, max_discarded: int = 8
    ) -> dict[str, list[dict[str, Any]]]:
        """Return compact recent favorite and discarded listings for LLM preference calibration."""

        def _compact(row: sqlite3.Row) -> dict[str, Any]:
            return {
                "id": row["id"],
                "title": row["title"] or "",
                "zone": row["zone"] or "",
                "price_eur": row["price_eur"] or 0,
                "deep_score": row["deep_score"] or 0,
                "vision_tags": _decode_json_list(row["vision_tags_json"]),
                "pros": _decode_json_list(row["pros_json"])[:4],
                "cons": _decode_json_list(row["cons_json"])[:4],
                "ai_summary": row["ai_summary"] or "",
            }

        with self._lock:
            fav_rows = self._conn.execute(
                """
                SELECT * FROM listings
                WHERE is_favorite = 1 AND is_discarded = 0
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (max_favorites,),
            ).fetchall()
            disc_rows = self._conn.execute(
                """
                SELECT * FROM listings
                WHERE is_discarded = 1
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (max_discarded,),
            ).fetchall()

        return {
            "favorites": [_compact(r) for r in fav_rows],
            "discarded": [_compact(r) for r in disc_rows],
        }


def get_db() -> Database:
    """Return the process-wide thread-safe Database singleton."""
    global _DB_INSTANCE
    with _DB_LOCK:
        if _DB_INSTANCE is None:
            _DB_INSTANCE = Database()
        return _DB_INSTANCE
