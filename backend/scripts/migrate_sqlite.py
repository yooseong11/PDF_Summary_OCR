"""v0.05 이전 SQLite(backend/data/pdfbrief.db) 데이터를 PostgreSQL 로 옮긴다.

  uv run python -m scripts.migrate_sqlite                 # backend/data/pdfbrief.db → .env 의 DATABASE_URL
  uv run python -m scripts.migrate_sqlite <sqlite 경로>

- 문서 ID 를 그대로 유지한다 (업로드 원본 경로·화면 링크가 그대로 맞도록). 이미 있는 ID 는 건너뛴다 → 여러 번 실행해도 안전.
- 임베딩은 차원이 VECTOR(1024) 와 같을 때만 옮긴다. 아니면 건너뛰고, 나중에 POST /api/search/reindex 로 다시 만든다.
- SQLite 파일은 지우지 않는다 (확인 후 직접 정리).
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

from app import config, db


def _local_ts(s: str) -> datetime:
    """SQLite 의 시각 문자열(시간대 없음, 이 PC 현지 시각) → 시간대 있는 datetime."""
    return datetime.fromisoformat(s).astimezone()


def migrate(sqlite_path: Path, url: str) -> dict:
    src = sqlite3.connect(sqlite_path)
    src.row_factory = sqlite3.Row
    db.init(url)
    stats = {"documents": 0, "skipped": 0, "chunks": 0, "chunks_skipped": 0}
    try:
        with db._conn() as c:
            existing = {r["id"] for r in c.execute("SELECT id FROM documents").fetchall()}
            for d in src.execute("SELECT * FROM documents ORDER BY id"):
                if d["id"] in existing:
                    stats["skipped"] += 1
                    continue
                c.execute(
                    "INSERT INTO documents (id, file_name, stored_path, file_size, file_type, page_count, ocr_used,"
                    " ocr_model, extract_s, created_at) OVERRIDING SYSTEM VALUE VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (d["id"], db._file_name(d["file_name"]), d["stored_path"], d["file_size"], d["file_type"],
                     d["page_count"], bool(d["ocr_used"]), db._cut(d["ocr_model"], 100), d["extract_s"],
                     _local_ts(d["created_at"])))
                with c.cursor() as cur:
                    cur.executemany("INSERT INTO pages (document_id, page_no, text, source) VALUES (%s,%s,%s,%s)",
                                    [(d["id"], p["page_no"], p["text"], p["source"]) for p in
                                     src.execute("SELECT * FROM pages WHERE document_id = ?", (d["id"],))])
                s = src.execute("SELECT * FROM summaries WHERE document_id = ?", (d["id"],)).fetchone()
                if s:
                    c.execute("INSERT INTO summaries (document_id, overview, key_points, conclusion, llm, llm_model,"
                              " elapsed_s, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                              (d["id"], s["overview"], db.Jsonb(json.loads(s["key_points"])), s["conclusion"],
                               "local" if s["llm"] in ("local", "ollama") else s["llm"], db._cut(s["llm_model"], 100),
                               s["elapsed_s"], _local_ts(s["created_at"])))
                with c.cursor() as cur:
                    cur.executemany("INSERT INTO keywords (document_id, idx, word, category, pages) VALUES (%s,%s,%s,%s,%s)",
                                    [(d["id"], k["idx"], db._cut(k["word"], 100), db._cut(k["category"], 50),
                                      json.loads(k["pages"])) for k in
                                     src.execute("SELECT * FROM keywords WHERE document_id = ?", (d["id"],))])
                rows = []
                for ch in src.execute("SELECT * FROM chunks WHERE document_id = ?", (d["id"],)):
                    v = np.frombuffer(ch["vector"], dtype=np.float32)
                    if len(v) != db.EMBED_DIM:
                        stats["chunks_skipped"] += 1
                        continue
                    rows.append((d["id"], ch["idx"], ch["page_no"], ch["text"], db._cut(ch["model"], 100), v))
                with c.cursor() as cur:
                    cur.executemany("INSERT INTO chunks (document_id, idx, page_no, text, model, embedding)"
                                    " VALUES (%s,%s,%s,%s,%s,%s)", rows)
                stats["chunks"] += len(rows)
                stats["documents"] += 1
            # ID 를 직접 넣었으므로 다음 자동 번호를 최대값 뒤로 맞춘다
            c.execute("SELECT setval(pg_get_serial_sequence('documents', 'id'),"
                      " GREATEST((SELECT COALESCE(MAX(id), 0) FROM documents), 1),"
                      " (SELECT COUNT(*) > 0 FROM documents))")
    finally:
        src.close()
        db.close()
    return stats


def main(argv: list[str]) -> int:
    path = Path(argv[0]) if argv else config.resolve(config.get().get("storage", {}).get("data_dir", "data")) / "pdfbrief.db"
    if not path.exists():
        print(f"SQLite 파일이 없습니다: {path}")
        return 1
    stats = migrate(path, config.database_url())
    print(f"옮김: 문서 {stats['documents']}건, 청크 {stats['chunks']}개"
          f" / 건너뜀: 이미 있는 문서 {stats['skipped']}건, 차원이 다른 청크 {stats['chunks_skipped']}개")
    if stats["chunks_skipped"]:
        print("→ 백엔드 실행 후 POST /api/search/reindex 로 임베딩을 다시 만드세요.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
