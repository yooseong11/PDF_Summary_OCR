# 0002. extract 패키지를 입력·텍스트·OCR 하위 폴더로 분류

## 결정
추출 관련 코드를 `services/extract/` 아래로 모으고 역할별로 나눈다. `inputs/`(validation·convert·hwp·office·office_fonts), `text/`(pdf_layout·_tables_child), `ocr/`(blocks·surya·figures)로 두고, 단계를 조율하는 `readers`·`context`·`geometry`는 루트에 둔다. 옛 경로에는 재수출 shim을 두지 않고 모든 참조를 새 경로로 바꾼다. 공개 이름(`extract.__all__`)은 그대로다.

## 이유
추출 전용 모듈이 `services/` 최상위에 흩어져 있어 어느 파일이 어느 단계인지 알기 어려웠다. hwp·office는 `main.py`·`documents.py`도 쓰지만 성격이 '입력 변환'이라 같은 폴더에 둔다. shim이 있으면 `monkeypatch.setattr("app.services.office....")` 같은 문자열 경로가 shim 이름을 패치해 실제 모듈에 닿지 않는다.

## 버린 대안
- extract 안 6개 파일만 분류: 폴더당 1~2개라 효과가 작고 흩어진 모듈은 그대로 남는다.
- 파일 이름 접두어만 정리: 폴더 경계로 의존 방향을 드러내지 못한다.
