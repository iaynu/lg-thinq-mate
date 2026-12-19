# 시연 장소 사진 (출처 확인 전, 시연용)

**이 사진들은 출처 확인 전이고 시연용으로만 쓴다.** 1~12번은 작가·라이선스·원본 URL이 없고 16번은 라이선스 유형이 확인되지 않았다(`credits.json`). 발표 영상·공개 페이지 같은 외부 공개 자료에 쓰기 전에 출처와 표기를 확인한다.

2026-12-17 주인 결정으로 화면용으로 줄인 16장을 저장소에 올린다. 원본은 올리지 않는다.

## 올린 사진

- 16장, `tour-<contentid>.jpg`, 합계 약 4.8MB(장당 140~410KB). 긴 변 최대 1600px, EXIF·GPS·색 프로필을 지운 판이다.
- 여미온 황리단길점(`tour-2904241.jpg`, 표 DB 번호 238, 황리단길 거리 사진)은 사람 얼굴과 간판 전화번호를 흐리게 처리한 판이다.
- 원본(합계 약 43MB, EXIF·GPS 있음)은 저장소 밖에 둔다. 출처 확인은 원본(EXIF)으로 한다.
- 사진이 없어도 화면은 돈다. 사진이 없으면 기본 그림을 쓴다.

## 장소 64곳 사진(places64)

`server/travel/fixtures/places64.json`(시연 장소 64곳, `docs/iaynu/places-64.md`)의 사진은 `P<번호>.jpg`(장소의 `place_id`와 같은 이름, 예: `P201.jpg`)다. **라이선스(CC BY·BY-SA)와 작가·원본 URL이 분명한 21장만** 올렸고, 긴 변 1000px 이하·장당 약 150KB·EXIF 없음으로 줄인 판이다. 나머지 43장(유튜브 썸네일 31, 출처 미확인 11, 병합 전에 뺀 P156 1)은 올리지 않았다. 사진마다 작가·라이선스는 `credits.json`의 같은 키(`set: "places64"`)에 있고, CC 표기(작가·라이선스·변경 표시)는 화면에 쓸 때 지켜야 한다. 시연 16곳 사진(`tour-*.jpg`)과 `credits.json`의 그 줄들은 바꾸지 않았다.

## 파일 이름 규칙

- `tour-<contentid>.jpg`: 장소의 `place_id`와 같은 이름이다(예: 불국사 `tour-126166` → `tour-126166.jpg`).
- 지역 파일 `server/travel/fixtures/demo16.json`의 장소마다 `provenance.photo_file`에 같은 이름이 있다.
- 16장 목록과 작가·라이선스·원본 URL은 `credits.json`(`place_id` → 파일·작가·라이선스·원본 URL, 모르는 값은 "확인 전")에 있다. 자세한 내용은 `docs/iaynu/places-16.md` 6절.

## 올리지 않는 것

- `.gitignore`는 이 폴더에서 `README.md`, `credits.json`, `tour-*.jpg`, `P<번호 3자리>.jpg`만 올린다. 하위 폴더(원본 폴더 등)와 다른 이름의 파일(표의 처음 이름 `<DB 번호>_<이름>.jpg` 등)은 제외된다.
- 테스트(`server/tests/test_demo16_fixture.py`)가 사진 16장의 이름, EXIF 없음, 장당 450KB 이하, 합계 5.5MB 이하를 확인한다.
