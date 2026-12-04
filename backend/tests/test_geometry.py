"""services/geometry·textutil — 리팩터링 전 구현의 식을 기준으로 같은 값을 내는지 (무작위 박스 비교)."""
from __future__ import annotations

import random

import pytest

from app.services import textutil
from app.services.extract import geometry


# ---- 리팩터링 전 구현 (extract.py / pdf_layout.py 에 있던 식 그대로) ----------------------------
def _old_box_area(bb) -> float:
    try:
        return max(0.0, bb[2] - bb[0]) * max(0.0, bb[3] - bb[1])
    except (TypeError, IndexError):
        return 0.0


def _old_inside_frac(inner, outer) -> float:
    try:
        ix0, iy0 = max(inner[0], outer[0]), max(inner[1], outer[1])
        ix1, iy1 = min(inner[2], outer[2]), min(inner[3], outer[3])
    except (TypeError, IndexError):
        return 0.0
    base = _old_box_area(inner)
    if base <= 0 or ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return (ix1 - ix0) * (iy1 - iy0) / base


def _old_iou(a, b) -> float:
    try:
        ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
        ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    except (TypeError, IndexError):
        return 0.0
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    union = _old_box_area(a) + _old_box_area(b) - inter
    return inter / union if union > 0 else 0.0


def _old_overlaps(a, b) -> bool:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return False
    inter = (ix1 - ix0) * (iy1 - iy0)
    area = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return area > 0 and inter / area > 0.3


def _old_center_inside(ln, bb) -> bool:
    return bb[0] <= (ln[0] + ln[2]) / 2 <= bb[2] and bb[1] <= (ln[1] + ln[3]) / 2 <= bb[3]


def _old_pad(box, pad):
    return [max(0.0, box[0] / 1000 - pad), max(0.0, box[1] / 1000 - pad),
            min(1.0, box[2] / 1000 + pad), min(1.0, box[3] / 1000 + pad)]


def _boxes(n: int, seed: int, hi: int = 1000):
    rnd = random.Random(seed)
    for _ in range(n):
        x0, y0 = rnd.randint(0, hi - 10), rnd.randint(0, hi - 10)
        yield [x0, y0, x0 + rnd.randint(0, hi // 2), y0 + rnd.randint(0, hi // 2)]   # 폭·높이 0 인 박스도 나온다


def test_matches_old_implementations_on_random_boxes():
    boxes = list(_boxes(60, 1))
    for a in boxes:
        assert geometry.box_area(a) == _old_box_area(a)
        for b in boxes:
            assert geometry.inside_frac(a, b) == _old_inside_frac(a, b)
            assert geometry.iou(a, b) == _old_iou(a, b)
            assert geometry.overlaps(a, b) == _old_overlaps(a, b)
            assert geometry.center_inside(a, b) == _old_center_inside(a, b)


def test_pad_box_matches_old_formula():
    for box in _boxes(80, 2):
        for pad in (0.0, 0.02, 0.5):
            assert geometry.pad_box(box, pad) == _old_pad(box, pad)


def test_broken_coordinates_do_not_raise_for_ratio_functions():
    """OCR 이 좌표를 깨뜨려도(None·짧은 목록) 포함·IoU·면적은 0 으로 처리 — 병합이 죽지 않게."""
    for bad in (None, [], [1, 2], "x"):
        assert geometry.box_area(bad) == 0.0
        assert geometry.inside_frac(bad, [0, 0, 10, 10]) == 0.0
        assert geometry.inside_frac([0, 0, 10, 10], bad) == 0.0
        assert geometry.iou(bad, [0, 0, 10, 10]) == 0.0


def test_known_values():
    assert geometry.inside_frac([10, 10, 20, 20], [0, 0, 100, 100]) == 1.0
    assert geometry.inside_frac([0, 0, 10, 10], [5, 0, 15, 10]) == pytest.approx(0.5)
    assert geometry.iou([0, 0, 10, 10], [0, 0, 10, 10]) == 1.0
    assert geometry.iou([0, 0, 10, 10], [20, 20, 30, 30]) == 0.0
    # overlaps 는 '작은 박스 기준' — 큰 박스 안에 작은 박스가 통째로 들면 IoU 는 낮아도 겹침은 100%
    big, small = [0, 0, 100, 100], [10, 10, 20, 20]
    assert geometry.iou(big, small) == pytest.approx(0.01) and geometry.overlaps(big, small)
    assert not geometry.overlaps([0, 0, 10, 10], [9, 9, 20, 20])          # 겹침 1/100 < 30%
    assert geometry.overlaps([0, 0, 10, 10], [5, 0, 20, 10], ratio=0.4)    # 50% > 40%


def test_center_inside_uses_first_four_values_of_line():
    line = (10.0, 10.0, 30.0, 20.0, "텍스트")                              # pdf_layout 의 줄 튜플: 뒤에 글이 붙음
    assert geometry.center_inside(line, (0, 0, 20, 15))                    # 중심 (20, 15) — 경계 포함
    assert not geometry.center_inside(line, (0, 0, 19.9, 15))


def test_pad_box_clamps_to_page():
    f = geometry.pad_box([0, 0, 1000, 1000], 0.05)
    assert f == [0.0, 0.0, 1.0, 1.0]


# ---- textutil -------------------------------------------------------------------------------
def test_squash_ignores_whitespace_case_and_none():
    assert textutil.squash(" Hello \n World\t") == "helloworld"
    assert textutil.squash("한 글\n입 니 다") == "한글입니다"
    assert textutil.squash(None) == "" and textutil.squash("") == ""
