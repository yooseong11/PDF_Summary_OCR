"""마이그레이션 실행기(app/migrations.py): 번호 규칙, 순서대로 한 번씩 적용, 실패 롤백, 적용된 파일 변경 거부, 동시 시작.

실제 스키마와 섞이지 않게 버전 테이블은 schema_version_t, 시험용 테이블은 mig_probe_* 를 쓴다.
"""
from __future__ import annotations

import logging
import threading

import psycopg
import pytest
from conftest import TEST_DB, needs_db

from app import migrations
from app.migrations import MigrationError, apply, discover

TABLE = "schema_version_t"


def _write(d, name, sql):
    (d / name).write_text(sql, encoding="utf-8", newline="")


@pytest.fixture
def mdir(tmp_path):
    d = tmp_path / "migrations"
    d.mkdir()
    return d


@pytest.fixture
def probe_db():
    """시험 전후로 시험용 테이블과 버전 테이블을 지운다."""
    def clean():
        with psycopg.connect(TEST_DB, autocommit=True) as c:
            for (t,) in c.execute("SELECT tablename FROM pg_tables WHERE tablename LIKE 'mig_probe_%'").fetchall():
                c.execute(f'DROP TABLE "{t}" CASCADE')
            c.execute(f"DROP TABLE IF EXISTS {TABLE}")
    clean()
    yield
    clean()


def _tables():
    with psycopg.connect(TEST_DB) as c:
        return {r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE tablename LIKE 'mig_probe_%'")}


def _versions():
    with psycopg.connect(TEST_DB) as c:
        return c.execute(f"SELECT version, name FROM {TABLE} ORDER BY version").fetchall()


# ------------------------------------------------------------------ 파일 규칙 (DB 없이)
def test_real_migrations_are_valid_and_start_with_baseline():
    found = discover()
    assert found and found[0].name == "001_baseline.sql"
    assert [m.version for m in found] == list(range(1, len(found) + 1))


def test_discover_orders_by_number(mdir):
    _write(mdir, "002_b.sql", "SELECT 2;")
    _write(mdir, "001_a.sql", "SELECT 1;")
    assert [m.name for m in discover(mdir)] == ["001_a.sql", "002_b.sql"]


@pytest.mark.parametrize("bad", ["1_a.sql", "001-a.sql", "001_A.sql", "001.sql", "abc_a.sql", "001_a.SQL"])
def test_discover_rejects_bad_names(mdir, bad):
    _write(mdir, "001_ok.sql", "SELECT 1;")
    _write(mdir, bad, "SELECT 1;")
    with pytest.raises(MigrationError, match="형식"):
        discover(mdir)


def test_discover_rejects_duplicate_and_gap(mdir):
    _write(mdir, "001_a.sql", "SELECT 1;")
    _write(mdir, "001_b.sql", "SELECT 1;")
    with pytest.raises(MigrationError, match="겹칩니다"):
        discover(mdir)
    (mdir / "001_b.sql").unlink()
    _write(mdir, "003_c.sql", "SELECT 1;")
    with pytest.raises(MigrationError, match="빠짐없이"):
        discover(mdir)


def test_checksum_ignores_line_endings(mdir):
    _write(mdir, "001_a.sql", "SELECT 1;\nSELECT 2;\n")
    lf = discover(mdir)[0].checksum
    _write(mdir, "001_a.sql", "SELECT 1;\r\nSELECT 2;\r\n")
    assert discover(mdir)[0].checksum == lf                      # Windows 에서 git 이 줄바꿈을 바꿔도 같은 파일
    _write(mdir, "001_a.sql", "SELECT 1;\nSELECT 3;\n")
    assert discover(mdir)[0].checksum != lf


# ------------------------------------------------------------------ 적용 (DB)
@needs_db
def test_applies_in_order_once_and_records(mdir, probe_db):
    _write(mdir, "001_a.sql", "CREATE TABLE mig_probe_a (id int PRIMARY KEY);")
    _write(mdir, "002_b.sql", "CREATE TABLE mig_probe_b (id int REFERENCES mig_probe_a);")   # 001 이 먼저여야 성공
    done = apply(TEST_DB, mdir, TABLE)
    assert [m.name for m in done] == ["001_a.sql", "002_b.sql"]
    assert _tables() == {"mig_probe_a", "mig_probe_b"} and _versions() == [(1, "001_a.sql"), (2, "002_b.sql")]
    assert apply(TEST_DB, mdir, TABLE) == []                     # 두 번째는 아무것도 하지 않는다 (CREATE TABLE 이 다시 실행되면 실패)


@needs_db
def test_only_new_files_run_later(mdir, probe_db):
    _write(mdir, "001_a.sql", "CREATE TABLE mig_probe_a (id int);")
    apply(TEST_DB, mdir, TABLE)
    _write(mdir, "002_b.sql", "CREATE TABLE mig_probe_b (id int);")
    assert [m.name for m in apply(TEST_DB, mdir, TABLE)] == ["002_b.sql"]


@needs_db
def test_failed_file_rolls_back_entirely_and_keeps_earlier(mdir, probe_db):
    _write(mdir, "001_a.sql", "CREATE TABLE mig_probe_a (id int);")
    _write(mdir, "002_bad.sql", "CREATE TABLE mig_probe_b (id int); INSERT INTO 없는테이블 VALUES (1);")
    with pytest.raises(MigrationError, match="002_bad.sql"):
        apply(TEST_DB, mdir, TABLE)
    assert _tables() == {"mig_probe_a"}                          # 002 는 일부도 남지 않는다
    assert _versions() == [(1, "001_a.sql")]
    _write(mdir, "002_bad.sql", "CREATE TABLE mig_probe_b (id int);")   # 고쳐서 다시 시작하면 이어서 적용 (적용 전이라 바꿔도 됨)
    assert [m.name for m in apply(TEST_DB, mdir, TABLE)] == ["002_bad.sql"]


@needs_db
def test_changed_applied_file_is_refused(mdir, probe_db):
    _write(mdir, "001_a.sql", "CREATE TABLE mig_probe_a (id int);")
    apply(TEST_DB, mdir, TABLE)
    _write(mdir, "001_a.sql", "CREATE TABLE mig_probe_a (id int, extra int);")
    with pytest.raises(MigrationError, match="내용이 바뀌었습니다") as e:
        apply(TEST_DB, mdir, TABLE)
    assert "002_이름.sql" in str(e.value)                         # 어떻게 해야 하는지 알려 준다


@needs_db
def test_crlf_rewrite_of_applied_file_is_accepted(mdir, probe_db):
    _write(mdir, "001_a.sql", "CREATE TABLE mig_probe_a (id int);\n")
    apply(TEST_DB, mdir, TABLE)
    _write(mdir, "001_a.sql", "CREATE TABLE mig_probe_a (id int);\r\n")
    assert apply(TEST_DB, mdir, TABLE) == []


@needs_db
def test_db_newer_than_app_warns_and_continues(mdir, probe_db, caplog):
    _write(mdir, "001_a.sql", "CREATE TABLE mig_probe_a (id int);")
    apply(TEST_DB, mdir, TABLE)
    with psycopg.connect(TEST_DB, autocommit=True) as c:
        c.execute(f"INSERT INTO {TABLE} (version, name, checksum) VALUES (9, '009_future.sql', %s)", ("0" * 64,))
    with caplog.at_level(logging.WARNING, logger="pdfbrief.migrations"):
        assert apply(TEST_DB, mdir, TABLE) == []
    assert "새 버전" in caplog.text


@needs_db
def test_concurrent_starts_apply_each_file_once(mdir, probe_db):
    _write(mdir, "001_a.sql", "CREATE TABLE mig_probe_a (id int); SELECT pg_sleep(0.5);")   # 겹치면 두 번째가 'already exists' 로 실패
    results, errors = [], []

    def run():
        try:
            results.append(len(apply(TEST_DB, mdir, TABLE)))
        except Exception as e:                                    # noqa: BLE001 — 실패를 모아서 단언
            errors.append(e)
    ts = [threading.Thread(target=run) for _ in range(3)]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    assert not errors, errors
    assert sorted(results) == [0, 0, 1]                           # 한 프로세스만 적용, 나머지는 이미 적용된 것을 봄
    assert _versions() == [(1, "001_a.sql")]


def test_unreachable_db_raises_operational_error_not_migration_error(mdir):
    _write(mdir, "001_a.sql", "SELECT 1;")
    with pytest.raises(psycopg.OperationalError):                 # db.init 이 안내 문구(DBUnavailable)로 바꾸는 신호
        apply("postgresql://nobody:x@127.0.0.1:1/none?connect_timeout=2", mdir, TABLE)
