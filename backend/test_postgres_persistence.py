"""
Records must outlive the process that wrote them, and an older build must not delete a newer build's data.
Needs a server: TEST_DATABASE_URL=postgresql://... pytest backend/test_postgres_persistence.py
"""
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import inspect, text

from backend.database import SessionLocal, engine, init_db
from backend.sidecar.models import CRMClient

ROOT = Path(__file__).resolve().parent.parent
needs_postgres = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="TEST_DATABASE_URL is not Postgres")


def cold_start(code: str) -> str:
    """Runs code in a new process set up like a Vercel production function."""
    env = {
        **os.environ, "VERCEL": "1", "VERCEL_ENV": "production",
        "DATABASE_URL": engine.url.render_as_string(hide_password=False),
    }
    res = subprocess.run([sys.executable, "-c", f"import api.index\n{code}"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr[-2000:]
    return res.stdout


@needs_postgres
def test_client_written_by_one_instance_is_read_by_the_next():
    email = f"restart-{uuid.uuid4().hex[:8]}@example.com"
    imports = "from backend.database import SessionLocal\nfrom backend.sidecar.models import CRMClient\ndb = SessionLocal()\n"
    cold_start(imports + f"db.add(CRMClient(full_name='Restart Guest', email='{email}'))\ndb.commit()")
    assert "Restart Guest" in cold_start(imports + f"print(db.query(CRMClient).filter_by(email='{email}').one().full_name)")


@needs_postgres
def test_older_build_keeps_a_newer_builds_columns_and_can_still_write():
    init_db()
    column = f"newer_{uuid.uuid4().hex[:8]}"
    email = f"rollback-{uuid.uuid4().hex[:8]}@example.com"
    with SessionLocal() as db:
        db.add(CRMClient(full_name="Rollback Guest", email=email))
        db.commit()
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE crm_clients ADD COLUMN {column} VARCHAR(50)"))
        conn.execute(text(f"UPDATE crm_clients SET {column} = 'keep me'"))
        conn.execute(text(f"ALTER TABLE crm_clients ALTER COLUMN {column} SET NOT NULL"))
    try:
        init_db()
        with engine.connect() as conn:
            assert conn.execute(text(f"SELECT {column} FROM crm_clients WHERE email = :e"), {"e": email}).scalar() == "keep me"
        with SessionLocal() as db:
            db.add(CRMClient(full_name="Later Guest", email=f"later-{email}"))
            db.commit()
        assert column in {c["name"] for c in inspect(engine).get_columns("crm_clients")}
    finally:
        with engine.begin() as conn:
            conn.execute(text(f"ALTER TABLE crm_clients DROP COLUMN {column}"))


def test_health_says_whether_records_persist(admin_client):
    assert admin_client.get("/api/v1/health").json()["databasePersistent"] is True


def test_demo_guests_cannot_be_loaded_on_the_live_site(admin_client, monkeypatch):
    monkeypatch.setenv("VERCEL_ENV", "production")
    assert admin_client.post("/api/v1/sidecar/system/seed-synthetic-data").status_code == 404
    assert admin_client.post("/api/v1/sidecar/intakes/seed-demo").status_code == 404
