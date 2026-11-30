"""Testes do db.py: escrita atomica, backup rotativo e load tolerante."""

import json

import db


def test_roundtrip(tmp_path):
    path = tmp_path / "db.json"
    recs = [{"item_number": "KF40977", "uploaded_at": "2026-01-02T00:00:00"}]
    db.save_db(recs, path=path, backup_dir=tmp_path / "backups")
    assert db.load_db(path) == recs


def test_no_tmp_leftover(tmp_path):
    path = tmp_path / "db.json"
    db.save_db([{"a": 1}], path=path, backup_dir=tmp_path / "backups")
    assert not (tmp_path / "db.json.tmp").exists()
    assert path.exists()


def test_load_missing_returns_empty(tmp_path):
    assert db.load_db(tmp_path / "nao-existe.json") == []


def test_load_corrupt_returns_empty(tmp_path):
    path = tmp_path / "db.json"
    path.write_text("{invalido", encoding="utf-8")
    assert db.load_db(path) == []


def test_load_non_list_returns_empty(tmp_path):
    path = tmp_path / "db.json"
    path.write_text('{"a": 1}', encoding="utf-8")
    assert db.load_db(path) == []


def test_load_backfills_uploaded_at(tmp_path):
    path = tmp_path / "db.json"
    path.write_text('[{"item_number": "X"}]', encoding="utf-8")
    assert db.load_db(path)[0]["uploaded_at"] == "2026-01-01T00:00:00"


def test_backup_created_on_overwrite(tmp_path):
    path = tmp_path / "db.json"
    bdir = tmp_path / "backups"
    db.save_db([{"v": 1}], path=path, backup_dir=bdir)
    db.save_db([{"v": 2}], path=path, backup_dir=bdir)
    backups = list(bdir.glob("resultados_gaw-*.json"))
    assert len(backups) == 1
    assert json.loads(backups[0].read_text(encoding="utf-8")) == [{"v": 1}]
    assert db.load_db(path)[0]["v"] == 2  # load ainda preenche uploaded_at


def test_prune_keeps_last_n(tmp_path):
    bdir = tmp_path / "backups"
    bdir.mkdir()
    for i in range(12):
        (bdir / f"resultados_gaw-20260101-0000{i:02d}.json").write_text("[]", encoding="utf-8")
    db.prune_backups(bdir, keep=10)
    assert len(list(bdir.glob("resultados_gaw-*.json"))) == 10


def test_data_dir_env(monkeypatch, tmp_path):
    import importlib

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    importlib.reload(db)
    try:
        assert db.DB_PATH == tmp_path / "resultados_gaw.json"
        assert db.BACKUP_DIR == tmp_path / "backups"
        db.save_db([{"v": 1}])
        assert (tmp_path / "resultados_gaw.json").exists()
        assert db.load_db()[0]["v"] == 1
    finally:
        monkeypatch.undo()
        importlib.reload(db)
