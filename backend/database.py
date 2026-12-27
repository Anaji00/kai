import os
import logging
from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool, QueuePool
from backend.config import settings

logger = logging.getLogger("kai_database")

db_url = settings.DATABASE_URL
# Automatically normalize legacy postgres:// URLs to postgresql://
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)
# Name the installed driver explicitly: newer SQLAlchemy releases default bare postgresql:// to psycopg 3.
if db_url.startswith("postgresql://"):
    db_url = db_url.replace("postgresql://", "postgresql+psycopg2://", 1)

is_vercel = os.getenv("VERCEL") == "1"
is_serverless = is_vercel or bool(os.getenv("AWS_LAMBDA_FUNCTION_NAME"))

if "sqlite" in db_url:
    # Serverless runtime hygiene: Vercel / Lambda filesystems outside /tmp are read-only
    if is_serverless:
        # /tmp is per-instance and wiped on cold start, so bookings written there silently disappear.
        if settings.ENVIRONMENT == "production":
            raise RuntimeError(
                "DATABASE_URL must point at PostgreSQL in production on serverless hosting; "
                "SQLite would lose every booking on the next cold start."
            )
        db_url = "sqlite:////tmp/kai_sanctuary.db"
        logger.warning(f"Serverless preview without DATABASE_URL (VERCEL={is_vercel}): using ephemeral {db_url}. Data will not persist.")

    engine = create_engine(
        db_url,
        connect_args={"check_same_thread": False},
        echo=False
    )

    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()
else:
    # Production-ready PostgreSQL connection pooling
    # In serverless/Vercel environments or PgBouncer transaction pooling, use NullPool to prevent connection leaks
    _parsed_db_url = make_url(db_url)
    is_pgbouncer = _parsed_db_url.port == 6543 or "pgbouncer" in _parsed_db_url.query
    if is_serverless or is_pgbouncer:
        engine = create_engine(
            db_url,
            poolclass=NullPool,
            pool_pre_ping=True,
            echo=False
        )
        logger.info("Configured serverless PostgreSQL engine with NullPool and pre-ping.")
    else:
        engine = create_engine(
            db_url,
            pool_size=10,
            max_overflow=20,
            pool_pre_ping=True,
            pool_recycle=3600,
            echo=False
        )
        logger.info("Configured production PostgreSQL connection pool with pre-ping and recycle hooks.")

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Arbitrary fixed key for pg_advisory_xact_lock; identifies "KAI schema init" across all processes.
_SCHEMA_INIT_LOCK_KEY = 4827163


def init_db():
    """
    Creates and migrates the schema. On Postgres this holds an advisory lock, because several workers or
    serverless instances starting together would otherwise race and crash on duplicate table creation.
    A transaction-scoped lock also works through transaction-mode connection poolers.
    """
    if engine.dialect.name == "postgresql":
        from sqlalchemy import text
        # The serverless engine opens a new connection per statement. Schema checks run about a hundred of
        # them on every cold start, so they share a short-lived pool instead.
        init_engine = create_engine(db_url, poolclass=QueuePool, pool_size=2, max_overflow=2)
        try:
            with init_engine.begin() as lock_conn:
                lock_conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _SCHEMA_INIT_LOCK_KEY})
                _apply_schema(init_engine)
        finally:
            init_engine.dispose()
    else:
        _init_db_schema()


def _init_db_schema():
    _apply_schema(engine)


RETREAT_AIRPORTS = {
    "cozumel-2027": "CZM",
    "puerto-vallarta-2027": "PVR",
    "nosara-2027": "LIR",
    "amalfi-2027": "NAP",
    "bali-2027": "DPS",
    "riviera-2026": "CUN",
}


def _move_marival_bookings(db, slugs) -> int:
    """
    Gives bookings still on Marival's old January dates the dates its retreat has now, with their checklist tasks.
    Otherwise the CRM chases a balance and flights for a January trip that is not happening.
    """
    from datetime import date
    from backend.models import SanctuaryCohort
    from backend.sidecar.models import CRMTrip
    from backend.sidecar.services.crm_ledger import CANCELLED_STATUSES
    from backend.sidecar.services.guest_profile import parse_trip_window
    from backend.sidecar.services.task_templates import move_with_trip

    january = (date(2027, 1, 28), date(2027, 1, 31))
    cohort = db.query(SanctuaryCohort).filter(SanctuaryCohort.slug.in_(slugs)).first()
    if not cohort or not cohort.dates or parse_trip_window(cohort.dates) == january:
        return 0
    moved = 0
    for trip in db.query(CRMTrip).filter(CRMTrip.sanctuary_slug.in_(slugs)):
        if (trip.status or "").upper() in CANCELLED_STATUSES | {"COMPLETED"} or parse_trip_window(trip.dates) != january:
            continue
        old_dates, trip.dates = trip.dates, cohort.dates
        move_with_trip(db, trip, old_dates, trip.sanctuary_slug)
        moved += 1
    db.commit()
    if moved:
        logger.info(f"Moved {moved} Marival Armony booking(s) to {cohort.dates}.")
    return moved


def _apply_schema(engine):
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    import backend.models as core_models  # noqa: F401
    import backend.sidecar.models as sidecar_models  # noqa: F401
    Base.metadata.create_all(bind=engine)

    # Automatic schema migration check for newly added columns.
    # Column types are compiled for the active dialect (DATETIME on SQLite, TIMESTAMP on PostgreSQL)
    # and each ALTER runs in its own transaction so one failure can't skip the rest.
    from sqlalchemy import inspect, text, Boolean, DateTime, JSON, String, Text

    def _ddl(col_type) -> str:
        return col_type.compile(dialect=engine.dialect)

    pending_columns = {
        "staging_intakes": [
            ("wellness_profile", f"{_ddl(JSON())} DEFAULT '{{}}'"),
            ("clinical_screening_enabled", f"{_ddl(Boolean())} DEFAULT FALSE"),
            ("crm_trip_id", _ddl(String(64))),
            ("crm_contact_id", _ddl(String(64))),
            ("sub_trip_id", _ddl(String(64))),
            ("group_cohort_id", _ddl(String(64))),
            ("synced_at", _ddl(DateTime())),
        ],
        "action_drafts": [
            ("scheduled_for", _ddl(DateTime())),
            ("recipient_email", _ddl(String(128))),
            ("recipient_phone", _ddl(String(32))),
            ("provider_message_id", _ddl(String(128))),
            ("dispatched_at", _ddl(DateTime())),
            ("dispatched_by", _ddl(String(64))),
            ("dispatch_error", _ddl(Text())),
            ("target_entity_type", _ddl(String(64))),
            ("target_entity_id", _ddl(String(64))),
            ("target_entity_version_hash", _ddl(String(64))),
            ("staged_patch_json", _ddl(Text())),
            ("reviewed_by_operator_id", _ddl(String(36))),
            ("reviewed_at", _ddl(DateTime())),
        ],
        "webhook_event_logs": [
            ("provider_event_id", _ddl(String(128))),
        ],
        "ground_transfer_records": [
            ("chauffeur_notes", _ddl(Text())),
        ],
        "sanctuary_cohorts": [
            ("resort_name", _ddl(String(160))),
            ("gateway_airport", _ddl(String(16))),
            ("room_tiers", f"{_ddl(JSON())} DEFAULT '[]'"),
            ("deposit_due_date", _ddl(String(32))),
            ("final_payment_due_date", _ddl(String(32))),
            ("supplier_deposit_cutoff", _ddl(String(32))),
            ("rooming_list_cutoff", _ddl(String(32))),
            ("attrition_cutoff", _ddl(String(32))),
        ],
        "crm_clients": [
            ("activity_log", f"{_ddl(JSON())} DEFAULT '[]'"),
            ("waiver_status", f"{_ddl(String(32))} DEFAULT 'PENDING'"),
            ("waiver_signed_at", _ddl(DateTime())),
            ("medical_clearance_status", f"{_ddl(String(32))} DEFAULT 'PENDING_REVIEW'"),
            ("companion_id", _ddl(String(36))),
            ("companion_name", _ddl(String(128))),
            ("seeking_roommate", f"{_ddl(Boolean())} DEFAULT FALSE"),
            ("roommate_preferences", _ddl(String(256))),
            ("referred_by", _ddl(String(128))),
            ("alumni_cohorts", f"{_ddl(JSON())} DEFAULT '[]'"),
            ("uploaded_documents", f"{_ddl(JSON())} DEFAULT '[]'"),
        ],
        "crm_trips": [
            ("activity_timeline", f"{_ddl(JSON())} DEFAULT '[]'"),
            ("companion_trip_id", _ddl(String(36))),
        ],
    }

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    for table, columns in pending_columns.items():
        if table not in tables:
            continue
        existing_cols = {c["name"] for c in inspector.get_columns(table)}
        for col_name, col_ddl in columns:
            if col_name in existing_cols:
                continue
            try:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_ddl}"))
                logger.info(f"Migrated schema: Added {col_name} column to {table}")
            except Exception as e:
                logger.error(f"Schema migration failed for {table}.{col_name}: {e}")

    # Dynamic column reconciler: ensures any model column defined in SQLAlchemy is safely added to existing tables
    for table_name, table_obj in Base.metadata.tables.items():
        if table_name not in tables:
            continue
        existing_cols = {c["name"] for c in inspector.get_columns(table_name)}
        for column in table_obj.columns:
            if column.name in existing_cols:
                continue
            try:
                col_type = column.type.compile(dialect=engine.dialect)
                default_clause = ""
                if column.server_default is not None:
                    default_clause = f" DEFAULT {column.server_default.arg}"
                elif column.default is not None and hasattr(column.default, "arg") and isinstance(column.default.arg, (int, float, str, bool)):
                    val = column.default.arg
                    if isinstance(val, bool):
                        val_str = "TRUE" if val else "FALSE"
                    elif isinstance(val, (int, float)):
                        val_str = str(val)
                    else:
                        val_str = f"'{val}'"
                    default_clause = f" DEFAULT {val_str}"
                
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column.name} {col_type}{default_clause}"))
                logger.info(f"Auto-migrated missing column: {table_name}.{column.name}")
            except Exception as e:
                logger.warning(f"Auto-migration column notice for {table_name}.{column.name}: {e}")

    # 3a. Reconcile and drop obsolete legacy columns (e.g. tern_sync_status NOT NULL constraint)
    legacy_copy_pairs = [
        ("crm_clients", "tern_contact_id", "crm_contact_id"),
        ("crm_trips", "tern_trip_id", "crm_trip_id"),
        ("vendor_supplier_records", "tern_supplier_id", "supplier_code"),
        ("vendor_supplier_records", "tern_deep_link", "dossier_url"),
        ("staged_voucher_diffs", "tern_cohort_count", "crm_cohort_count"),
        ("staging_intakes", "tern_trip_id", "crm_trip_id"),
        ("staging_intakes", "tern_contact_id", "crm_contact_id"),
        ("staging_intakes", "tern_sub_trip_id", "sub_trip_id"),
        ("staging_intakes", "tern_group_trip_id", "group_cohort_id"),
    ]
    inspector = inspect(engine)
    for tbl_name, old_col, new_col in legacy_copy_pairs:
        if tbl_name not in tables:
            continue
        col_names = {c["name"] for c in inspector.get_columns(tbl_name)}
        if old_col in col_names and new_col in col_names:
            try:
                with engine.begin() as conn:
                    conn.execute(text(f"UPDATE {tbl_name} SET {new_col} = {old_col} WHERE {new_col} IS NULL AND {old_col} IS NOT NULL"))
            except Exception as e:
                logger.debug(f"Legacy column copy skipped for {tbl_name}.{old_col}: {e}")

    inspector = inspect(engine)
    for table_name, table_obj in Base.metadata.tables.items():
        if table_name not in tables:
            continue
        model_cols = [c.name for c in table_obj.columns]
        model_col_set = set(model_cols)
        db_cols = inspector.get_columns(table_name)
        extra_cols = [c["name"] for c in db_cols if c["name"] not in model_col_set]
        if not extra_cols:
            continue

        if engine.dialect.name == "postgresql":
            # A column this code doesn't know usually belongs to a newer deployment: after a rollback, or while
            # two versions run side by side, dropping it would destroy live data. Keep it, and only lift
            # NOT NULL so this version can still insert rows.
            primary_key = set(inspector.get_pk_constraint(table_name).get("constrained_columns") or [])
            for col in db_cols:
                if col["name"] not in extra_cols or col["name"] in primary_key:
                    continue
                if not col["nullable"] and col.get("default") is None:
                    try:
                        with engine.begin() as conn:
                            conn.execute(text(f'ALTER TABLE {table_name} ALTER COLUMN "{col["name"]}" DROP NOT NULL'))
                    except Exception as e:
                        logger.error(f"Could not relax unknown column {table_name}.{col['name']}: {e}")
            logger.warning(f"Kept columns unknown to this version on {table_name}: {', '.join(extra_cols)}")
            continue

        # Drop any indexes referencing obsolete columns first
        try:
            for idx in inspector.get_indexes(table_name):
                idx_name = idx.get("name")
                idx_cols = idx.get("column_names") or []
                if idx_name and any(ic in extra_cols for ic in idx_cols):
                    with engine.begin() as conn:
                        conn.execute(text(f"DROP INDEX IF EXISTS {idx_name}"))
        except Exception as e:
            logger.debug(f"Index cleanup notice on {table_name}: {e}")

        rebuild_needed = False
        for extra_col in extra_cols:
            try:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {table_name} DROP COLUMN {extra_col}"))
                logger.info(f"Dropped obsolete column: {table_name}.{extra_col}")
            except Exception as e:
                logger.warning(f"Direct DROP COLUMN failed for {table_name}.{extra_col} ({e}); scheduling table rebuild.")
                rebuild_needed = True
                break

        if rebuild_needed and engine.dialect.name == "sqlite":
            try:
                temp_table = f"{table_name}__rebuild_tmp"
                cols_csv = ", ".join(model_cols)
                with engine.begin() as conn:
                    conn.execute(text("PRAGMA foreign_keys=OFF"))
                    conn.execute(text(f"ALTER TABLE {table_name} RENAME TO {temp_table}"))
                table_obj.create(bind=engine, checkfirst=True)
                with engine.begin() as conn:
                    conn.execute(text(f"INSERT INTO {table_name} ({cols_csv}) SELECT {cols_csv} FROM {temp_table}"))
                    conn.execute(text(f"DROP TABLE {temp_table}"))
                    conn.execute(text("PRAGMA foreign_keys=ON"))
                logger.info(f"Rebuilt SQLite table {table_name} without obsolete columns {extra_cols}")
            except Exception as e:
                logger.error(f"SQLite table rebuild failed for {table_name}: {e}")

    # 3b. Ensure critical unique and search indexes exist
    pending_indexes = [
        ("ix_webhook_event_logs_provider_event_id", "webhook_event_logs", "provider_event_id", True),
    ]
    for idx_name, tbl, col, is_unique in pending_indexes:
        if tbl in tables:
            try:
                unique_clause = "UNIQUE " if is_unique else ""
                with engine.begin() as conn:
                    conn.execute(text(f"CREATE {unique_clause}INDEX IF NOT EXISTS {idx_name} ON {tbl} ({col})"))
            except Exception as e:
                logger.warning(f"Index creation notice for {idx_name}: {e}")

    # 4. Auto-seed sanctuary cohorts from the retreats catalog. Retreats added to the catalog
    # later (e.g. Cozumel) are seeded into databases that already have cohorts.
    # Cohort slugs use the retreat id, which is what bookings and CRM trips store as sanctuary_slug.
    try:
        from backend.models import SanctuaryCohort
        from backend.services.retreats_service import RETREATS_CATALOG
        with SessionLocal() as db:
            existing_slugs = {(s or "").lower() for (s,) in db.query(SanctuaryCohort.slug).all()}
            missing = [
                r for r in RETREATS_CATALOG
                if r["id"].lower() not in existing_slugs and r.get("slug", "").lower() not in existing_slugs
            ]
            if missing:
                for r in missing:
                    cohort = SanctuaryCohort(
                        slug=r["id"],
                        title=r.get("title", ""),
                        destination=r.get("destination", ""),
                        country=r.get("country", ""),
                        dates=r.get("dates", ""),
                        year=r.get("year", 2027),
                        season=r.get("season", "Winter"),
                        duration=r.get("duration", "7 Days / 6 Nights"),
                        capacity_limit=r.get("spotsTotal", 14),
                        spots_remaining=r.get("baseSpotsRemaining", 4),
                        investment_starting=r.get("investmentStarting", "$3,850"),
                        tagline=r.get("tagline"),
                        description=r.get("description"),
                        hero_image=r.get("heroImage"),
                        gateway_airport=RETREAT_AIRPORTS.get(r["id"]),
                        status="OPEN"
                    )
                    db.add(cohort)
                db.commit()
                logger.info(f"Seeded {len(missing)} database-backed sanctuary cohort(s) from the retreats catalog.")
    except Exception as e:
        logger.warning(f"SanctuaryCohort auto-seed notice: {e}")

    # 4b. Marival Armony moved from January 28 – 31 to fall 2027. Cohorts seeded with the old dates are
    # corrected here; one that staff have already given other dates is left alone.
    try:
        from backend.models import SanctuaryCohort
        from backend.services.retreats_service import RETREATS_CATALOG
        marival = next(r for r in RETREATS_CATALOG if r["id"] == "puerto-vallarta-2027")
        with SessionLocal() as db:
            moved = db.query(SanctuaryCohort).filter(
                SanctuaryCohort.slug.in_([marival["id"], marival["slug"]]),
                SanctuaryCohort.dates == "January 28 – 31, 2027",
            ).update(
                {
                    "dates": marival["dates"],
                    "season": marival["season"],
                    "tagline": marival["tagline"],
                    "description": marival["description"],
                },
                synchronize_session=False,
            )
            db.commit()
            if moved:
                logger.info("Moved the Marival Armony cohort to fall 2027.")
            _move_marival_bookings(db, [marival["id"], marival["slug"]])
    except Exception as e:
        logger.warning(f"Marival Armony date update notice: {e}")

    # 4b2. Every seeded retreat used to get Puerto Vallarta's airport, which the booking form then put on guests' flights.
    try:
        from backend.models import SanctuaryCohort
        with SessionLocal() as db:
            for slug, airport in RETREAT_AIRPORTS.items():
                if airport != "PVR":
                    db.query(SanctuaryCohort).filter(
                        SanctuaryCohort.slug == slug, SanctuaryCohort.gateway_airport == "PVR"
                    ).update({"gateway_airport": airport}, synchronize_session=False)
            db.commit()
    except Exception as e:
        logger.warning(f"Retreat airport correction notice: {e}")

    # 4b3. Destinations and suppliers seeded in the old wording, and the invented reviews, transfers,
    # suppliers and studios that came with them.
    try:
        from backend.sidecar.services.plain_wording import refresh_seeded_texts
        with SessionLocal() as db:
            changed = refresh_seeded_texts(db)
            if changed:
                logger.info(f"Brought {changed} seeded row(s) to the plain wording.")
    except Exception as e:
        logger.warning(f"Plain wording notice: {e}")

    # 4c. Website intakes used to copy all health notes into the diet field, which kitchens and hotels are shown.
    # Those copies are cut down to food and allergy details. The full text stays in health_notes.
    try:
        from backend.sidecar.models import CRMClient
        from backend.sidecar.services.guest_safety import kitchen_notes
        with SessionLocal() as db:
            copied = db.query(CRMClient).filter(
                CRMClient.source == "WEBSITE_INTAKE",
                CRMClient.dietary_requirements.isnot(None),
                CRMClient.dietary_requirements == CRMClient.health_notes,
            ).all()
            trimmed = 0
            for guest in copied:
                diet = kitchen_notes(guest.health_notes) or None
                if diet != guest.dietary_requirements:
                    guest.dietary_requirements = diet
                    trimmed += 1
            db.commit()
            if trimmed:
                logger.info(f"Removed health notes from the diet field of {trimmed} guest(s).")
    except Exception as e:
        logger.warning(f"Diet field cleanup notice: {e}")

    # 5. First operator account
    try:
        from backend.services.auth_service import ensure_bootstrap_operator
        with SessionLocal() as db:
            ensure_bootstrap_operator(db)
    except Exception as e:
        logger.error(f"Bootstrap operator creation failed: {e}")
