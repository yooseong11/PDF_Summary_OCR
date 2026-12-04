"""find_tables 격리 실행 자식 프로세스 (pdf_layout._safe_find_tables 전용).

PyMuPDF 의 표 탐색은 특정 PDF 에서 세그폴트를 낸다 (실측: LibreOffice 변환본).
메인 프로세스가 죽지 않게 여기서만 실행한다.

stdin: PDF 바이트, argv[1]: 쪽 번호(0부터). stdout: JSON [{bbox, rows}].
실패하면 0이 아닌 exit (부모는 표 없음으로 처리).
"""
import json
import sys


def main() -> int:
    import pymupdf

    pageno = int(sys.argv[1])
    data = sys.stdin.buffer.read()
    out = []
    for t in pymupdf.open(stream=data, filetype="pdf")[pageno].find_tables().tables:
        out.append({"bbox": list(t.bbox),
                    "rows": [[list(c) if c is not None else None for c in row.cells]
                             for row in t.rows]})
    sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
