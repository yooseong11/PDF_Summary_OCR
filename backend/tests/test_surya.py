"""Surya 출력 파서 테스트."""
from app.services.extract.ocr.surya import parse_surya_blocks

SAMPLE = (
    "<|Section-Header|><|25|><|41|><|447|><|100|><h2>제목 글</h2>"
    "<|Figure|><|45|><|187|><|462|><|927|>"
    "<img alt=\"Bar chart\"/><p class=\"img-text\">8.1%p</p><p class=\"chart-axes\">x: gender</p>"
    "<table class=\"chart-data\"><tr><th>Gender<th>Percentage"
    "<tr><td>남자<td>50.9%<tr><td>여자<td>42.8%</table>"
    "<p class=\"img-desc\">A bar chart with a red arrow.</p>"
    "<|im_end!>"
)


def test_parse_types_and_mapping():
    out = parse_surya_blocks(SAMPLE, [0, 0, 1000, 1000])
    kinds = [(b["type"], b["text"][:20]) for b in out]
    assert kinds[0] == ("text", "제목 글")                     # 크롭 속 헤더도 내용이다
    assert kinds[1][0] == "table" and "50.9%" in out[1]["text"]
    assert out[2] == {"type": "image", "text": "8.1%p", "bbox": [45, 187, 462, 927]}
    assert all("red arrow" not in b["text"] for b in out)   # 영어 설명 prose 버림
    assert all("x: gender" not in b["text"] for b in out)   # 축 템플릿 prose 버림
    assert all("im_end" not in b["text"] for b in out)       # 미종결 토큰 잔해 제거


def test_parse_drops_bare_number_img_text():
    raw = ("<|Image|><|0|><|0|><|999|><|999|><p class=\"img-text\">202</p>"
           "<|Text|><|0|><|0|><|999|><|999|><p class=\"img-text\">8.1%p</p>")
    out = parse_surya_blocks(raw, [0, 0, 1000, 1000])
    assert [b["text"] for b in out] == ["8.1%p"]


def test_parse_maps_crop_coords_to_page():
    out = parse_surya_blocks("<|Text|><|0|><|0|><|1000|><|1000|><p>꽉참</p>", [100, 200, 500, 600])
    assert out[0]["bbox"] == [100, 200, 500, 600]


def test_parse_flags_missing_row_label():
    raw = ("<|Table|><|0|><|0|><|999|><|999|>"
           "<table><tr><th>연령<th>남자<tr><td>30대<td>50.9%<tr><td><td>70.3%</table>")
    out = parse_surya_blocks(raw, [0, 0, 1000, 1000])
    assert out[0]["type"] == "table"
    assert "| ? | 70.3% |" in out[0]["text"]              # 행 라벨 누락은 ? 표시


def test_parse_empty():
    assert parse_surya_blocks("", [0, 0, 1000, 1000]) == []
    assert parse_surya_blocks("그냥 글자", [0, 0, 1000, 1000]) == []
    assert parse_surya_blocks("<|Text|><|0|><|0|><|9|><|9|><p></p>", [0, 0, 1000, 1000]) == []
