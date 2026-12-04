"""스키마 마이그레이션 실행기: backend/migrations/NNN_이름.sql 을 번호 순서대로 한 번씩 적용하고 schema_version 에 기록한다.

- 각 파일은 한 트랜잭션으로 실행된다 (실패하면 그 파일은 반영되지 않고 시작이 중단됨).
- 001_baseline.sql 은 여러 번 실행해도 안전하게 쓰여 있어, 버전 기록이 없는 기존 DB 도 같은 방식으로 현재 스키마가 된다.
- 이미 적용한 파일의 내용이 바뀌었으면(체크섬 불일치) 시작을 거부한다 — 스키마를 바꾸려면 새 번호 파일을 추가한다.
- 동시에 여러 프로세스가 시작해도 어드바이저리 락으로 한 번에 하나만 적용한다.
- DB 가 코드보다 새 버전이면(옛 앱으로 되돌린 경우) 경고만 하고 계속한다.
"""
from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg import sql

log = logging.getLogger("pdfbrief.migrations")

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
VERSION_TABLE = "schema_version"
_LOCK_KEY = 7_207_001                       # pg_advisory_lock 키 (이 앱의 마이그레이션 전용)
_NAME = re.compile(r"^(\d{3,})_[a-z0-9][a-z0-9_]*\.sql$")


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str                               # 파일 이름 (001_baseline.sql)
    sql: str
    checksum: str


def _checksum(text: str) -> str:
    """줄바꿈(CRLF/LF)이 달라도 같은 값 — Windows 에서 git 이 줄바꿈을 바꿔도 거부되지 않게."""
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def discover(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    """폴더의 마이그레이션을 번호순으로. 이름 형식이 틀리거나 번호가 겹치거나 건너뛰면 MigrationError.
    확장자가 .sql 인 파일(대소문자 무관)은 전부 검사한다 — 오타 난 이름이 조용히 무시되어 적용이 빠지지 않게."""
    found: dict[int, Migration] = {}
    for path in sorted(p for p in directory.iterdir() if p.is_file() and p.suffix.lower() == ".sql"):
        m = _NAME.match(path.name)
        if not m:
            raise MigrationError(f"마이그레이션 파일 이름이 NNN_이름.sql 형식이 아닙니다: {path.name}")
        version = int(m.group(1))
        if version in found:
            raise MigrationError(f"마이그레이션 번호 {version} 가 겹칩니다: {found[version].name}, {path.name}")
        text = path.read_text(encoding="utf-8")
        found[version] = Migration(version, path.name, text, _checksum(text))
    migrations = [found[v] for v in sorted(found)]
    for i, mig in enumerate(migrations, start=1):
        if mig.version != i:
            raise MigrationError(f"마이그레이션 번호가 {i} 부터 빠짐없이 이어져야 합니다 ({mig.name} 앞에 {i} 번이 없음)")
    return migrations


def apply(url: str, directory: Path = MIGRATIONS_DIR, table: str = VERSION_TABLE) -> list[Migration]:
    """아직 적용하지 않은 마이그레이션을 순서대로 적용하고, 이번에 적용한 목록을 돌려준다.
    접속 실패(OperationalError)는 그대로 올린다 — 호출하는 쪽(db.init)이 안내 문구로 바꾼다."""
    migrations = discover(directory)
    tbl = sql.Identifier(table)
    applied_now: list[Migration] = []
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (_LOCK_KEY,))
        try:
            conn.execute(sql.SQL(
                "CREATE TABLE IF NOT EXISTS {} (version INTEGER PRIMARY KEY, name TEXT NOT NULL,"
                " checksum CHAR(64) NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())").format(tbl))
            done = {r[0]: (r[1], r[2].strip()) for r in conn.execute(
                sql.SQL("SELECT version, name, checksum FROM {}").format(tbl)).fetchall()}
            known = {m.version for m in migrations}
            if newer := sorted(v for v in done if v not in known):
                log.warning("DB 스키마가 이 앱보다 새 버전입니다 (적용된 번호 %s, 이 앱의 최신 %s) — 앱을 최신으로 올리세요",
                            newer, migrations[-1].version if migrations else 0)
            for mig in migrations:
                if mig.version in done:
                    name, checksum = done[mig.version]
                    if checksum != mig.checksum:
                        raise MigrationError(
                            f"이미 적용된 마이그레이션 {name} 의 내용이 바뀌었습니다. 적용된 파일은 고치지 말고, "
                            f"스키마를 바꾸려면 {len(migrations) + 1:03d}_이름.sql 처럼 새 번호 파일을 추가하세요.")
                    continue
                try:
                    with conn.transaction():
                        conn.execute(mig.sql)
                        conn.execute(sql.SQL("INSERT INTO {} (version, name, checksum) VALUES (%s, %s, %s)").format(tbl),
                                     (mig.version, mig.name, mig.checksum))
                except psycopg.OperationalError:
                    raise
                except psycopg.Error as e:
                    raise MigrationError(f"마이그레이션 {mig.name} 적용 실패 (반영되지 않음): {e}") from e
                log.info("마이그레이션 적용: %s", mig.name)
                applied_now.append(mig)
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (_LOCK_KEY,))
    return applied_now


if __name__ == "__main__":                  # uv run python -m app.migrations  (백엔드를 띄우지 않고 스키마만 맞출 때)
    from . import config
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    done = apply(config.database_url())
    print("적용한 마이그레이션:", ", ".join(m.name for m in done) or "없음 (이미 최신)")
