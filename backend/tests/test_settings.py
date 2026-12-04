"""설정 타입 뷰(settings.py·config.settings) — 기본값이 예전 코드에 흩어져 있던 값과 같은지, 호출부가 그대로 동작하는지."""
from __future__ import annotations

import os

import pytest
from pydantic import ValidationError

from app import config
from app.errors import FileTooLarge, InvalidFileType
from app.services.extract.inputs import office
from app.services.extract.text import pdf_layout
from app.services.extract import validate
from app.settings import Settings, _Section

# 리팩터링 전에 각 호출부에 박혀 있던 기본값 (cfg.get("x", {}).get("y", 기본값))
OLD_INLINE_DEFAULTS = {
    "server.host": "127.0.0.1", "server.port": 8000, "server.cors_origins": ["*"], "server.https": False,
    "storage.data_dir": "data", "storage.log_dir": "logs",
    "upload.max_mb": 20,
    "extract.min_text_chars": 20, "extract.render_dpi": 150, "extract.max_side": 1600,
    "extract.broken_text_ratio": 0.1, "extract.max_pages": 300,
    "extract.image_ocr.enabled": True, "extract.image_ocr.min_area_ratio": 0.02, "extract.image_ocr.min_side_pt": 40,
    "extract.image_ocr.repeat_pages": 3, "extract.image_ocr.covered_chars": 20, "extract.image_ocr.max_regions_per_page": 8,
    "extract.figure_fill.enabled": True, "extract.figure_fill.min_area_ratio": 0.03, "extract.figure_fill.max_per_page": 8,
    "extract.figure_fill.crop_dpi": 300, "extract.figure_fill.crop_pad": 0.02, "extract.figure_fill.uncovered_ink_ratio": 0.25,
    "summary.chunk_chars": 6000, "summary.max_chars": 60000, "summary.key_points": "3~7", "summary.keywords": "5~10",
    "summary.sections.min_chars": 1500, "summary.sections.max_sections": 8, "summary.sections.key_points": "2~4",
    "search.page_size": 10, "search.chunk_chars": 800, "search.top_k": 10,
    "hwp.timeout_s": 180, "hwp.profile": "print", "hwp.backend": "svg", "hwp.font_paths": [],
    "office.timeout_s": 180,
    "ai.mode": "local", "ai.timeout_s": 600,
}

# config.yaml 이 일부러 기본값과 다르게 두는 항목 — 새로 늘면 이 목록과 이유를 같이 고친다
YAML_INTENTIONAL_OVERRIDES = {"server.cors_origins", "upload.allowed_exts", "office.fonts"}


def _flat(m, prefix=""):
    out = {}
    for name in type(m).model_fields:
        v = getattr(m, name)
        if isinstance(v, _Section):
            out.update(_flat(v, f"{prefix}{name}."))
        else:
            out[f"{prefix}{name}"] = v
    return out


def _dig(s: Settings, dotted: str):
    for part in dotted.split("."):
        s = getattr(s, part)
    return s


# ------------------------------------------------------------------ 기본값
@pytest.mark.parametrize("path,expected", sorted(OLD_INLINE_DEFAULTS.items()))
def test_default_equals_old_inline_default(path, expected):
    got = _dig(Settings(), path)
    assert got == expected and type(got) is type(expected), f"{path}: {got!r} != 예전 기본값 {expected!r}"


def test_empty_config_gives_same_defaults_as_no_config():
    assert config.settings({}) == Settings()


def test_yaml_differs_from_defaults_only_where_intended():
    """config.yaml 에서 키를 지워도 동작이 안 변하게 — YAML 값은 모델 기본값과 같아야 한다 (의도한 3곳만 예외)."""
    defaults, from_yaml = _flat(Settings()), _flat(Settings.model_validate(config.load()))
    differing = {k for k in defaults if defaults[k] != from_yaml[k]}
    assert differing == YAML_INTENTIONAL_OVERRIDES, f"YAML 과 기본값이 다른 항목이 바뀜: {sorted(differing)}"


# ------------------------------------------------------------------ 입력 관용
def test_null_and_missing_sections_are_empty():
    s = config.settings({"extract": None, "search": {}, "summary": {"sections": None}, "office": None,
                         "ai": {"timeout_s": 5}})
    assert s.extract.image_ocr.enabled is True and s.search.top_k == 10
    assert s.summary.sections.max_sections == 8 and s.office.timeout_s == 180 and s.ai.timeout_s == 5


def test_nested_null_section():
    assert config.settings({"extract": {"image_ocr": None}}).extract.image_ocr.min_area_ratio == 0.02


def test_numeric_strings_and_numbers_for_text_fields_are_coerced():
    s = config.settings({"upload": {"max_mb": "30"}, "extract": {"max_pages": "12"}, "summary": {"key_points": 5}})
    assert s.upload.max_mb == 30 and s.extract.max_pages == 12 and s.summary.key_points == "5"


def test_null_paths_and_bins_are_allowed_like_before():
    s = config.settings({"server": {"certfile": None, "keyfile": None}, "hwp": {"bin": None}, "office": {"bin": None}})
    assert not s.server.certfile and not s.hwp.bin and not s.office.bin


def test_integers_stay_integers_in_json():
    """/api/config 가 예전처럼 20 (not 20.0), 600 을 돌려주도록 정수는 정수로 둔다."""
    s = config.settings({"upload": {"max_mb": 20}, "ai": {"timeout_s": 600}})
    assert type(s.upload.max_mb) is int and type(s.ai.timeout_s) is int


def test_unknown_keys_are_preserved_for_model_definitions():
    cfg = {"ai": {"ocr": [{"name": "m"}], "llm": {"local": {"name": "x"}}, "llamacpp": {"ctx": 1}},
           "hwp": {"fonts": ["A"]}, "extra_top": 1}
    s = config.settings(cfg)
    assert s.ai.model_extra["ocr"] == [{"name": "m"}] and s.ai.model_extra["llm"]["local"]["name"] == "x"
    assert s.hwp.model_extra["fonts"] == ["A"] and s.model_extra["extra_top"] == 1


def test_invalid_value_reports_field_path():
    with pytest.raises(ValidationError) as e:
        config.settings({"extract": {"figure_fill": {"max_per_page": "많이"}}})
    assert e.value.errors()[0]["loc"] == ("extract", "figure_fill", "max_per_page")


def test_settings_does_not_mutate_input():
    cfg = {"extract": {"max_pages": 3}}
    config.settings(cfg)
    assert cfg == {"extract": {"max_pages": 3}}


def test_settings_without_argument_uses_active_config():
    config.set_active(config.with_patch({"search": {"top_k": 3}}))
    try:
        assert config.settings().search.top_k == 3
    finally:
        config.set_active(config.load())


# ------------------------------------------------------------------ 활성 설정은 한 번만 검증
@pytest.fixture
def validations(monkeypatch):
    """Settings 검증(model_validate) 호출 수를 센다."""
    calls = []
    real = Settings.model_validate.__func__

    def counting(cls, obj, *a, **k):
        calls.append(obj)
        return real(cls, obj, *a, **k)
    monkeypatch.setattr(Settings, "model_validate", classmethod(counting))
    return calls


def test_active_settings_are_validated_once(validations):
    config.set_active(config.with_patch({"search": {"top_k": 3}}))
    try:
        first = config.settings()
        n = len(validations)
        for _ in range(50):
            assert config.settings() is first                       # 같은 객체
            assert config.settings(config.get()) is first           # 활성 dict 를 직접 넘겨도 같음
        assert len(validations) == n, f"검증이 반복됨: {len(validations) - n}번"
    finally:
        config.set_active(config.load())


def test_set_active_replaces_cached_settings():
    config.set_active(config.with_patch({"search": {"top_k": 3}}))
    try:
        assert config.settings().search.top_k == 3
        config.set_active(config.with_patch({"search": {"top_k": 7}}))
        assert config.settings().search.top_k == 7                  # 낡은 캐시를 돌려주지 않는다
    finally:
        config.set_active(config.load())


def test_other_dicts_are_still_validated_each_time(validations):
    cfg = {"extract": {"max_pages": 3}}                             # 활성 설정이 아닌 dict (테스트가 넘기는 일부 항목)
    config.settings(cfg)
    config.settings(cfg)
    assert [v for v in validations if v is cfg] == [cfg, cfg]
    assert config.settings(cfg) is not config.settings(cfg)


def test_invalid_active_config_is_not_cached():
    config.set_active({"extract": {"max_pages": "많이"}})
    try:
        with pytest.raises(ValidationError):
            config.settings()
        with pytest.raises(ValidationError):                        # 실패를 캐시해 두지 않고 계속 알린다
            config.settings()
    finally:
        config.set_active(config.load())


# ------------------------------------------------------------------ 호출부
def test_validate_default_and_configured_extensions():
    pdf = b"%PDF-1.4 x"
    assert validate(pdf, "a.pdf", {}) == "pdf"                                         # 설정 없음: 지원하는 확장자 전부
    with pytest.raises(InvalidFileType):
        validate(pdf, "a.exe", {})
    with pytest.raises(InvalidFileType):                                               # 설정이 허용 목록을 좁힘
        validate(b"\x89PNG\r\n\x1a\n", "a.png", {"upload": {"allowed_exts": [".pdf"]}})
    with pytest.raises(InvalidFileType):                                               # 빈 목록 = 아무것도 허용 안 함 (예전과 같음)
        validate(pdf, "a.pdf", {"upload": {"allowed_exts": []}})


def test_validate_size_limit_from_settings():
    with pytest.raises(FileTooLarge) as e:
        validate(b"%PDF-" + b"x" * 2000, "a.pdf", {"upload": {"max_mb": 0.001}})
    assert "0.001MB" in e.value.message


def test_pdf_layout_settings_equal_old_dict():
    assert pdf_layout.settings({}) == {"min_chars": 20, "image_ocr": True, "min_area": 0.02, "min_side": 40.0,
                                       "repeat_pages": 3, "covered_chars": 20, "max_regions": 8, "broken_ratio": 0.1}
    cfg = {"extract": {"min_text_chars": 5, "broken_text_ratio": 0.3, "image_ocr": {"enabled": False, "max_regions_per_page": 2}}}
    st = pdf_layout.settings(cfg)
    assert (st["min_chars"], st["broken_ratio"], st["image_ocr"], st["max_regions"]) == (5, 0.3, False, 2)
    assert pdf_layout.settings(cfg, image_ocr=True)["image_ocr"] is True              # 요청 값이 설정보다 우선


def test_api_config_reports_settings_with_same_json_types(client):
    j = client.get("/api/config").json()
    s = config.settings()
    assert j["max_upload_mb"] == s.upload.max_mb and isinstance(j["max_upload_mb"], int)
    assert j["ai_timeout_s"] == s.ai.timeout_s and j["page_size"] == s.search.page_size
    assert j["max_pages"] == s.extract.max_pages and j["image_ocr_default"] is s.extract.image_ocr.enabled
    assert j["allowed_exts"] == s.upload.allowed_exts and ".docx" in j["allowed_exts"]


def test_bad_config_value_stops_startup_with_clear_log(make_client, caplog):
    with pytest.raises(ValidationError):
        with make_client(patch={"extract": {"max_pages": "많이"}}):
            pass
    msg = " ".join(r.getMessage() for r in caplog.records)
    assert "시작 중단: config.yaml" in msg and "extract.max_pages" in msg


# ------------------------------------------------------------------ 환경변수 (한 곳에 모음)
def test_office_bin_env_names(monkeypatch):
    for n in ("OFFICE_BIN", "LIBREOFFICE_BIN", "SOFFICE_BIN"):
        monkeypatch.delenv(n, raising=False)
    assert config.office_bin_env() is None and config.office_system_bin_env() is None
    monkeypatch.setenv("OFFICE_BIN", "")
    assert config.office_bin_env() is None                                            # 빈 값은 없는 것
    monkeypatch.setenv("OFFICE_BIN", "/a/soffice")
    monkeypatch.setenv("SOFFICE_BIN", "/b/soffice")
    assert config.office_bin_env() == "/a/soffice" and config.office_system_bin_env() == "/b/soffice"
    monkeypatch.setenv("LIBREOFFICE_BIN", "/c/soffice")                                # LIBREOFFICE_BIN 이 SOFFICE_BIN 보다 먼저
    assert config.office_system_bin_env() == "/c/soffice"


def test_office_find_bin_order_config_then_env(monkeypatch, tmp_path):
    cfg_bin, env_bin = tmp_path / "cfg-soffice", tmp_path / "env-soffice"
    for f in (cfg_bin, env_bin):
        f.write_text("#!/bin/sh\n")
        f.chmod(0o755)
    monkeypatch.setenv("OFFICE_BIN", str(env_bin))
    assert office.find_bin({"office": {"bin": str(cfg_bin)}}) == str(cfg_bin)         # 설정이 환경변수보다 먼저
    assert office.find_bin({}) == str(env_bin)
    assert office.find_bin({"office": {"bin": str(tmp_path / "missing")}}) == str(env_bin)   # 설정 경로가 없으면 다음 후보


def test_rhwp_bin_env(monkeypatch, tmp_path):
    from app.services.extract.inputs import hwp
    exe = tmp_path / "rhwp"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    monkeypatch.setenv("RHWP_BIN", str(exe))
    assert config.rhwp_bin_env() == str(exe) and hwp.find_bin({}) == str(exe)
    monkeypatch.setenv("RHWP_BIN", "")
    assert config.rhwp_bin_env() is None


def test_tls_launched_flag_roundtrip(monkeypatch):
    monkeypatch.delenv(config.TLS_ACTIVE_ENV, raising=False)
    assert config.tls_launched() is False
    config.mark_tls_launched()
    assert config.tls_launched() is True and os.environ[config.TLS_ACTIVE_ENV] == "1"
    from app.main import TLS_ACTIVE_ENV                                               # 테스트·__main__ 이 쓰던 이름은 그대로
    assert TLS_ACTIVE_ENV == config.TLS_ACTIVE_ENV


def test_database_url_prefers_config_over_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://env/x")
    assert config.database_url({"database": {"url": "postgresql://cfg/y"}}) == "postgresql://cfg/y"
    assert config.database_url({}) == "postgresql://env/x"
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        config.database_url({})


# ------------------------------------------------------------------ 라우터는 앱에 붙은 설정을 쓴다 (전역 config.get() 이 아님)
def test_routers_use_app_state_cfg_not_global(make_client):
    """앱이 가진 설정과 전역 활성 설정이 달라도 라우터는 앱 설정을 따른다 (페이지 크기·업로드 상한)."""
    with make_client(patch={"search": {"page_size": 3}, "upload": {"max_mb": 5}}) as c:
        config.set_active(config.load())                            # 전역을 일부러 다른 값(기본 설정)으로
        try:
            assert c.get("/api/documents").json()["page_size"] == 3
            assert c.get("/api/config").json()["max_upload_mb"] == 5
            r = c.post("/api/documents", files={"file": ("big.pdf", b"%PDF-1.4 " + b"x" * (6 * 2**20), "application/pdf")})
            assert r.status_code == 413 and r.json()["error"]["code"] == "FILE_TOO_LARGE"   # 5MB 상한을 앱 설정에서 읽음
        finally:
            config.set_active(config.load())
