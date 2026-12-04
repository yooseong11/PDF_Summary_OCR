"""bbox 계산 공통 부품 (extract 의 OCR 블록 병합과 pdf_layout 의 표·글자 배치가 같이 쓴다).

박스는 [x0, y0, x1, y1]. extract 는 쪽 기준 0~1000, pdf_layout 은 PDF 포인트 — 계산은 단위와 무관하다.
지표가 서로 다르니 이름으로 구분한다:
- inside_frac : 안쪽 박스 면적 중 바깥 박스에 든 비율 (포함 여부)
- iou         : 합집합 대비 교집합 (비슷한 박스 판별)
- overlaps    : 작은 박스 기준 겹침 비율이 기준을 넘는지 (표 중복 등록 방지)
"""
from __future__ import annotations


def box_area(bb) -> float:
    try:
        return max(0.0, bb[2] - bb[0]) * max(0.0, bb[3] - bb[1])
    except (TypeError, IndexError):
        return 0.0


def inside_frac(inner, outer) -> float:
    """inner 면적 중 outer 안에 든 비율 (0~1). 좌표 하나라도 깨졌으면 0."""
    try:
        ix0, iy0 = max(inner[0], outer[0]), max(inner[1], outer[1])
        ix1, iy1 = min(inner[2], outer[2]), min(inner[3], outer[3])
    except (TypeError, IndexError):
        return 0.0
    base = box_area(inner)
    if base <= 0 or ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return (ix1 - ix0) * (iy1 - iy0) / base


def iou(a, b) -> float:
    """두 박스의 IoU (0~1)."""
    try:
        ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
        ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    except (TypeError, IndexError):
        return 0.0
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    union = box_area(a) + box_area(b) - inter
    return inter / union if union > 0 else 0.0


def overlaps(a, b, ratio: float = 0.3) -> bool:
    """두 박스가 서로 ratio(기본 30%) 넘게 겹치면 True — 겹친 면적을 더 작은 박스 면적으로 나눈 값 (표 중복 등록 방지)."""
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return False
    inter = (ix1 - ix0) * (iy1 - iy0)
    area = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return area > 0 and inter / area > ratio


def center_inside(line, box) -> bool:
    """line(앞 네 값이 x0,y0,x1,y1 인 튜플)의 중심점이 box 안(경계 포함)이면 True."""
    return box[0] <= (line[0] + line[2]) / 2 <= box[2] and box[1] <= (line[1] + line[3]) / 2 <= box[3]


def pad_box(box, pad: float = 0.0) -> list[float]:
    """0~1000 박스를 0~1 비율로 바꾸고 사방으로 pad 만큼 넓힌다 (0~1 밖은 잘라냄). 잘라내기(crop) 범위 계산용."""
    return [max(0.0, box[0] / 1000 - pad), max(0.0, box[1] / 1000 - pad),
            min(1.0, box[2] / 1000 + pad), min(1.0, box[3] / 1000 + pad)]
