from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest
from kubecost_engine.auth_billing import MultiTenantAuthManager
from kubecost_engine.persistence import SQLiteSaaSStore
from kubecost_engine.security import AuthenticationError


@pytest.fixture
def backup_tool():
    spec = importlib.util.spec_from_file_location(
        "backup", Path(__file__).resolve().parents[1] / "hack/control_plane_backup.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_backup_with_uncheckpointed_wal_and_no_overwrite(tmp_path, backup_tool):
    source, backup, restored = (
        tmp_path / name for name in ("source.db", "backup.db", "restored.db")
    )
    with sqlite3.connect(source) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE evidence (id TEXT)")
        conn.execute("INSERT INTO evidence VALUES ('preserved')")
        conn.commit()
        assert backup_tool.copy_database(source, backup)["integrity"] == "ok"
    backup_tool.copy_database(backup, restored)
    with sqlite3.connect(restored) as conn:
        assert conn.execute("SELECT id FROM evidence").fetchone()[0] == "preserved"
    with pytest.raises(ValueError):
        backup_tool.copy_database(source, backup)


def test_restore_replays_only_reviewed_profile_decisions(tmp_path, backup_tool):
    source, backup, restored = (tmp_path / name for name in ("live.db", "old.db", "restored.db"))
    store = SQLiteSaaSStore(str(source))
    try:
        for tenant in ("a", "b"):
            store.put_object(tenant, "user", "operator", {
                "id": "operator", "created_at": 123, "status": "active",
                "display_name": "Original " + tenant, "role": "viewer", "history": [],
            })
        key = MultiTenantAuthManager(store).issue_api_key("a", scopes=["enterprise:read"])
        store.put_object("a", "user_credential", key["key_id"], {"user_id": "operator"})
        backup_tool.copy_database(source, backup)
    finally:
        store.close()

    decision = {"tenant": "a", "id": "operator", "created_at": 123, "action": "remove_display_name"}
    with pytest.raises(ValueError, match="creation timestamp"):
        backup_tool.copy_database(backup, restored, profile_decisions=[decision, {**decision, "created_at": 456}])
    assert not restored.exists()
    corrected = {"tenant": "b", "id": "operator", "created_at": 123, "action": "correct", "display_name": "Alias"}
    backup_tool.copy_database(backup, restored, profile_decisions=[decision, decision, corrected])
    store = SQLiteSaaSStore(str(restored))
    try:
        user = store.get_object("a", "user", "operator")
        assert (user["status"], user["display_name"], user["version"]) == ("disabled", "[removed]", 2)
        with pytest.raises(AuthenticationError):
            MultiTenantAuthManager(store).verify_api_key(key["api_key"])
        other = store.get_object("b", "user", "operator")
        assert (other["status"], other["display_name"]) == ("active", "Alias")
    finally:
        store.close()


def test_newer_revocation_inventory_applies_to_older_snapshot(tmp_path, backup_tool):
    live, backup, manifest, restored = (tmp_path / n for n in ("live", "backup", "revocations.json", "restored"))
    store = SQLiteSaaSStore(str(live))
    try:
        manager = MultiTenantAuthManager(store)
        old = manager.issue_api_key("a")
        keep = manager.issue_api_key("b")
        digest = backup_tool.copy_database(live, backup)["sha256"]
        manager.rotate_api_key("a", old["key_id"])
        with sqlite3.connect(live) as connection:
            assert backup_tool.export_revocations(connection, manifest) == {"revoked_keys": 1}
        entries = json.loads(manifest.read_text(encoding="utf-8"))
        assert entries == [{"tenant": "a", "key_id": old["key_id"], "created_at": old["created_at"]}]
        backup_tool.copy_database(backup, restored, revocations=entries, expected_sha256=digest)
    finally:
        store.close()
    store = SQLiteSaaSStore(str(restored))
    try:
        manager = MultiTenantAuthManager(store)
        with pytest.raises(AuthenticationError):
            manager.verify_api_key(old["api_key"])
        assert manager.verify_api_key(keep["api_key"]).client_id == "b"
    finally:
        store.close()


def test_cli_verified_restore_rejects_modified_but_valid_database(tmp_path, backup_tool):
    source, backup, recovered = (tmp_path / n for n in ("live.db", "backup.db", "new.db"))
    with sqlite3.connect(source) as conn:
        conn.execute("CREATE TABLE records(value TEXT)")
        conn.execute("INSERT INTO records VALUES ('original')")
    command = [sys.executable, backup_tool.__file__]
    result = subprocess.check_output([*command, "backup", "--source", source, "--destination", backup], text=True)
    digest = json.loads(result)["sha256"]
    restore = [*command, "restore", "--source", backup, "--destination", recovered, "--expected-sha256", digest]
    subprocess.run(restore, check=True)
    # A logically valid replacement still passes SQLite's own integrity check.
    with sqlite3.connect(backup) as conn:
        conn.execute("UPDATE records SET value='changed'")
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    second = tmp_path / "second.db"
    refused = subprocess.run([*command, "restore", "--source", backup, "--destination", second,
                              "--expected-sha256", digest], capture_output=True, text=True)
    assert refused.returncode and "SHA-256 mismatch" in refused.stderr
    assert not second.exists()
    with sqlite3.connect(recovered) as conn:
        assert conn.execute("SELECT value FROM records").fetchone() == ("original",)


@pytest.mark.parametrize("suffix", ["-wal", "-shm", "-journal"])
def test_restore_rejects_stale_sidecars(tmp_path, backup_tool, suffix):
    source, restored = tmp_path / "source", tmp_path / "restored"
    with sqlite3.connect(source) as conn:
        conn.execute("CREATE TABLE records(value TEXT)")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    sidecar = tmp_path / (restored.name + suffix)
    sidecar.write_bytes(b"existing")
    with pytest.raises(ValueError, match="destination contains SQLite sidecars"):
        backup_tool.copy_database(source, restored, expected_sha256=digest)
    assert not restored.exists()
    assert sidecar.read_bytes() == b"existing"
    sidecar.rename(tmp_path / (source.name + suffix))
    with pytest.raises(ValueError, match="standalone backup"):
        backup_tool.copy_database(source, restored, expected_sha256=digest)
    assert not restored.exists()


@pytest.mark.parametrize("verify", [False, True])
def test_empty_file_cannot_be_published_as_a_healthy_database(tmp_path, backup_tool, verify):
    source, restored = tmp_path / "empty", tmp_path / "restored"
    source.touch()
    digest = hashlib.sha256(b"").hexdigest() if verify else None
    with pytest.raises(ValueError, match="empty source database"):
        backup_tool.copy_database(source, restored, expected_sha256=digest)
    assert not restored.exists()


def test_concurrent_restores_publish_one_complete_copy(tmp_path, backup_tool):
    sources = [tmp_path / name for name in ("first.db", "second.db")]
    dest = tmp_path / "restored.db"
    for source in sources:
        with sqlite3.connect(source) as conn:
            conn.execute("CREATE TABLE records(value TEXT)")
            conn.execute("INSERT INTO records VALUES (?)", (source.name,))

    def restore(source):
        try:
            backup_tool.copy_database(source, dest, expected_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
        except (ValueError, FileExistsError):
            return None
        return source.name

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [name for name in pool.map(restore, sources) if name]
    assert len(winners) == 1
    with sqlite3.connect(dest) as conn:
        assert conn.execute("SELECT value FROM records").fetchall() == [(winners[0],)]
