# Travel 모드 개발 B 작업 안내 (M3 영상·찜 + M7 장소 데이터 계층)

기준 문서는 「Travel 모드 팀 역할 분담 쉽게 보기」와 「길목 → Travel 모드 개정안·검증·레드팀 검토」 4-5장, 13-4, 13-6입니다.
이 문서는 기존 길목·자비스 코드 위에 개발 B 몫을 어떻게 얹었는지, 무엇이 남았는지를 적습니다.

## 1. 무엇이 어디에 있나

| 맡은 일 | 위치 | 상태 |
| --- | --- | --- |
| M7 바깥 서비스 창구 | `backend/app/providers/` | 장소 검색은 카카오 실제 호출과 녹화 응답 모두 동작. 경로·날씨는 녹화 응답만 |
| 목적지 좌표·주변 여행지(C-12) | `providers.locate()`, `providers.nearby()` | 카카오 주소·키워드·카테고리 검색과 녹화 응답 동작. 실제 키로는 아직 안 돌려 봄 |
| 사전 적재 장소(C-11) | `backend/data/preloaded_places.json` | 모양과 읽는 코드만 있음. 내용은 비어 있음 |
| 데모 지역 실사 팀 확인값 | `backend/data/team_survey.json`, `providers.team_fact()` | 모양과 읽는 코드만 있음. 내용은 비어 있음 |
| 관광공사 장소 | `providers/visitkorea.py`, `providers.tour()`, `travel/tour.py`, `scripts/load_tour.py` | 양평군 258곳 적재(2026-12-14, 관광공사 전체 306건 중 축제·여행코스·숙박 등 제외). 카카오와 이음 184, 확인 필요 42, 카카오에서 못 찾음 32 |
| 추천 후보 API | `GET /v1/places/nearby`, `travel/places_api.py` | 카카오·관광공사 통합 후보(가까운 순, 중복 없음) 동작. 모양은 [API 명세](API_CONTRACT.md#travel-장소-후보). 개발 C의 확인 필요 |
| 녹화 응답 | `backend/fixtures/providers/` | 지어낸 예시 값만 있음 |
| M3 영상 분석 작업 | `backend/app/travel/video_job.py` | 후보 → 검증 → 확정, 미확정(이유 표시), 사전 적재 대체, 여러 영상의 같은 장소 합치기(`merge_places`) 동작 |
| 영상 읽기 | `backend/app/travel/extract.py` | Gemini로 읽기. 긴 영상은 구간으로 나눠 동시에, 시각은 원본 기준 MM:SS, 다 읽으면 올린 파일 삭제, 사용량·비용 기록. 실제 영상으로 확인함(아래 8장) |
| 실제 영상 분석 실행 | `backend/scripts/analyze_video.py` | 파일 하나를 실제로 분석해 장소·근거 시각·비용을 출력. 실험용 `--youtube`(내려받지 않음) |
| 계약 초안 | `backend/app/travel/schemas.py`, `backend/app/providers/types.py` | 0일차 회의용 초안 |
| 영상 정답셋(D-1) | `backend/eval/`, `backend/app/travel/evalset.py`, `backend/scripts/eval_video.py` | 측정 코드만 있음. 정답셋은 비어 있음 |
| 영상 지시 주입 시험셋(D-7) | 정답셋의 `"purpose": "injection"`, 결과의 `injection_leaks` | 측정 코드만 있음. 시험 영상은 아직 없음 |
| [목업] 개발 C의 M4·M5 | `backend/app/travel/engine_mock.py` | C 개발이 끝났다고 가정한 stub. 후보 5개, 영업시간·주차·귀가 여유 판정, 코스 시각 계산 |
| 계약 테스트·골든 시나리오 | `backend/tests/test_travel_b.py` | 22개 통과. "목적지 양평" 관통 테스트가 목업 C까지 끝까지 돎 |
| 매일 자동 점검 | `.github/workflows/ci.yml` | 작성만 함. GitHub에 올려야 돌기 시작 |

## 2. 공개 인터페이스

```python
from app.providers import Providers, Area, Point

providers = Providers(settings, client)
await providers.search_places("카페", Area(lat=37.492, lng=127.488, radius_m=5000, label="양평군"))  # → PlaceHit[]
await providers.route_matrix([Point(lat=..., lng=...), ...])   # → RouteMatrix
await providers.route(origin, destination, via)                 # → Route 자동차 길찾기 한 건(길목의 우회 시간에 사용)
await providers.weather(area, t)                                # → WeatherReport
await providers.locate("양평")                                  # → Location[] 목적지 좌표 후보(여럿이면 M2가 되묻기)
await providers.nearby("attraction", area)                      # → PlaceHit[] attraction·culture·cafe·food
providers.preloaded("yangpyeong_01")                            # → PreloadedPlace[]
providers.team_fact(place_id)                                   # → TeamFact | None (영업시간·주차, source=team_survey)
providers.tour(area, "attraction")                             # → TourPlace[] 적재한 관광공사 장소(가까운 순, 바깥 호출 없음)
providers.usage()                                               # 서비스별 호출 수와 한도
```

```python
from app.travel.video_job import VideoJobs

jobs = VideoJobs(settings, providers, extractor, contents=찜_저장소에서_영상_찾는_함수, on_update=상태_알림_함수)
places = await jobs.analyze(content_id)   # → ExtractedPlace[]
job = jobs.submit(content_id)             # 바로 돌아오고, 상태는 on_update로 queued → analyzing → done/failed
```

`contents`와 `on_update`는 개발 A의 M6가 넘겨줍니다. M3는 저장하지 않고, M4를 직접 부르지 않습니다.

## 3. 지키는 규칙과 그 코드

- **바깥 서비스는 창구 하나(K-02).** 카카오를 부르는 코드는 `providers/kakao.py` 하나입니다. 기존 길목의 `video_places.py`, `video_scene.py`도 이 함수를 거치게 바꿨습니다.
- **관광공사와 카카오의 중복(`travel/tour.py`).** 이름이 정확히 같고(괄호·띄어쓰기, 한쪽에만 붙은 지역 이름과 본점 표시는 무시) 500m 안인 카카오 장소가 하나일 때만 같은 곳으로 잇습니다. 비슷한 이름만 있으면 잇지 않고 `unsure`와 후보 place_id를 남깁니다. `merge(nearby 결과, tour 결과)`가 중복을 없앤 `Spot[]`을 돌려주며, `maybe_same`이 있는 곳은 그 place_id와 함께 추천하지 않는 것이 안전합니다. 관광공사에만 있는 곳은 `place_id`가 없습니다.
- **관광공사 표시 조건.** 값은 저장할 수 있습니다(이용허락범위 제한 없음). 사진은 `image_license`를 따릅니다. 모두 출처 표시가 필요하고, `Type3`·`Type8`은 자르기·합성 같은 변경이 금지됩니다. 유형을 모르는 사진은 적재하지 않습니다.
- **호출 한도.** `providers/budget.py`가 하루·1분 호출 수를 세고, 넘으면 부르지 않고 `ProviderQuotaExceeded`를 올립니다.
- **결과는 저장하지 않고 place_id만(R-11).** `ExtractedPlace`에는 검색 결과의 이름·주소·좌표가 들어가지 않습니다. 저장해도 되는 값은 `storable(hit)`이 돌려줍니다.
- **값을 지어내지 않는다.** 받지 못한 값은 `ProviderUnavailable`로 올립니다. 순위·조건 판정·시간 계산은 하지 않습니다.
- **정밀도 우선(R-04).** 검색에서 한 곳으로 좁혀지고, 간판·자막·말 중 서로 다른 종류의 근거가 2개 이상일 때만 자동 확정합니다. 동명 지점과 근거 부족은 미확정으로 남기고 후보 place_id만 붙입니다. 장면만 보고 짐작한 곳과 검색에 없는 이름은 버립니다.
- **출처 표기(C-11).** 추출이 실패했거나 확정된 곳이 없으면 같은 `video_id`의 사전 적재 장소로 바꾸고 `source="preloaded"`, 사유(`fallback_reason`)를 남깁니다. `VIDEO_PRELOADED_ONLY=true`면 분석 없이 사전 적재만 씁니다.
- **인젝션(R-07).** 영상 속 글자와 말은 지시문과 분리해 넣고, 정해진 JSON만 받습니다. 순위·추천을 받는 칸이 없고, 이름 칸에 지시문이 들어오면 버립니다.
- **목적지는 시·군 단위를 먼저(C-12).** 여행 목적지는 보통 시·군이라, 시·군·구 단위 결과가 있으면 그것만 돌려줍니다. '양평'은 카카오 주소 검색에서 서울 영등포구 양평동만 나오므로 '양평시'·'양평군'으로 한 번 더 찾아 경기 양평군을 돌려줍니다. '양평동'처럼 동까지 말하면 동을 돌려줍니다.
- **목적지는 고르지 않는다(C-12).** `locate()`는 후보를 모두 돌려주고 하나를 고르지 않습니다(예: '광주' → 경기 광주시, 전남광주통합특별시). 못 찾으면 빈 목록이고 좌표를 짐작하지 않습니다. 반경·경로 주변 범위와 순위는 개발 C가 정합니다.
- **팀 확인값은 출처를 붙인다.** 실사 값은 `source="team_survey"`와 확인 날짜를 달고 나갑니다. 확인하지 않은 요일·장소는 비워 두어 M4가 "확인 불가"로 판정하게 합니다.
- **영상 권리.** 새 추출기는 YouTube 주소가 아니라 올린 파일만 읽습니다. 정답셋에는 `rights`를 꼭 적어야 합니다.

## 4. 실행

```powershell
Push-Location backend
..\.venv\Scripts\python.exe -m pytest -q                 # 전체 테스트
..\.venv\Scripts\python.exe -m pytest -q -m golden       # 골든 시나리오(개발 B 구간)
..\.venv\Scripts\python.exe scripts\eval_video.py --check # 정답셋·사전 적재 DB 검사
..\.venv\Scripts\python.exe scripts\analyze_video.py 영상.mp4  # 실제 영상 분석(Gemini 유료 호출, 결과는 화면에만)
..\.venv\Scripts\python.exe scripts\demo_b.py             # "목적지 양평" 시연 흐름을 단계별로 출력(키·비용 없음)
..\.venv\Scripts\python.exe scripts\demo_b.py --late 245  # 출발 지연 주입 → 귀가 여유 부족 장면
..\.venv\Scripts\python.exe scripts\load_tour.py load 경기도 양평군  # 관광공사 장소 적재·갱신(VISITKOREA_API_KEY 필요)
..\.venv\Scripts\python.exe scripts\load_tour.py link                # 카카오와 잇기(장소 하나에 검색 1회, 이어서 실행 가능. --retry는 못 이은 곳만 다시)
..\.venv\Scripts\python.exe scripts\load_tour.py review              # 확인 필요한 곳의 O/X 확인표(experiments/tour_review.csv) 만들기
..\.venv\Scripts\python.exe scripts\load_tour.py apply               # 확인표의 답 반영
..\.venv\Scripts\python.exe scripts\load_tour.py status              # 건수·적재 시각·잇기 결과(호출 없음)
Pop-Location
```

`.env`의 `PROVIDERS_MODE`: `auto`(카카오 키가 있으면 실제 호출, 없으면 녹화 응답), `live`, `replay`, `record`(실제 호출 뒤 녹화).

## 5. 팀과 정해야 하는 것

1. **개발 C에게:** `providers`의 함수 이름과 반환 모양(`providers/types.py`)을 확정해 주세요. 지금은 개발 B 초안입니다. `nearby`의 종류 4가지(관광명소·문화시설·카페·음식점)와 `TeamFact`의 영업시간 모양이 판정에 맞는지도 봐 주세요. 경로·날씨는 S4·S5 실험 결과(어느 서비스를 쓸지)를 받으면 붙입니다.
2. **개발 A에게:** `travel/schemas.py`를 `schemas.py`에 넣어 주세요. 문서에 없는데 더한 필드는 `ExtractedPlace.source`, `category`, `candidate_place_ids`와 `VideoJob`입니다. `video_id`를 무엇으로 할지(지금은 파일 이름)도 정해야 합니다.
3. **전원:** 자동 확정 기준(`VIDEO_AUTO_MIN_MATCH=0.8`, `VIDEO_AUTO_MIN_CLUES=2`)은 임시값입니다. S3 실험 뒤 정합니다.
4. **약관:** 카카오 응답을 녹화 파일로 남겨도 되는지 확인이 필요합니다. 확인 전에는 예시 값만 커밋합니다.

## 6. 남은 일(3주 일정 기준)

- **1주:** 실제 시연 영상으로 추출 실험(S3), 시연 영상의 사전 적재 장소 입력, 저장소를 GitHub에 올려 매일 자동 점검 켜기, 주말 "목적지 양평" 관통 테스트에 A·C의 stub 잇기(지금은 B 구간만: `locate → nearby → team_fact → analyze`)
- **2주:** 양평 실사 데이터(`team_survey.json` 약 30곳), 자동 확정 기준 확정, `locate`·`nearby`를 실제 카카오 키로 확인, 경로·날씨 실제 연결, 지시 주입 시험 영상 10개(D-7)
- **3주:** 영상 정답셋 약 20개 작성과 30% 봉인, 정밀도·재현율과 `injection_leaks` 측정, 호출 한도 점검(`providers.usage()`)

## 7. 개발 C 목업(engine_mock.py)

"목적지 양평" 관통 테스트를 B 혼자 끝까지 돌리려고, 개발 C의 개발이 끝났다고 가정하고 만든 stub입니다. 시그니처는 개정안 4-5의 `recommend`, `check`, `plan`과 4-3 데이터 계약을 따랐습니다.

- **흐름:** `locate("양평")` → `destination_area` → `nearby` + 찜(`analyze`) → `recommend`(최대 5개) → `route_matrix` → `plan`(도착·출발·귀가 시각과 조건 4상태)
- **원칙은 실제와 같게:** 받은 장소에서만 후보를 고르고, 이동 시간은 `route_matrix` 값만 쓰며, 실사하지 않은 곳은 `unknown`입니다. 귀가 여유 안쪽이면 충족이되 `margin_short` 표시(C-2)를 붙입니다.
- **목업이라 단순한 곳:** 취향 점수는 카테고리 가중치 하나, 체류 시간은 카테고리별 고정값(D-4 출처 미정), 경로 주변 범위(`corridor`)는 직선 근사입니다.
- **문서와 다른 점:** `Candidate.origin`은 13-5의 값(`wishlist`/`preloaded`/`destination_search`)을 썼습니다. 4-3의 값(`saved_exact`/`preference`/`similar_to`)과 다르니 0일차 회의에서 하나로 맞춰야 합니다. 코스 판정에 어느 방문지인지 알리려고 `ConditionCheck.place_id`를 더했습니다.
- 개발 C의 실제 구현이 나오면 그것으로 바꾸고, 이 파일은 지우지 않고 stub으로 남깁니다(통합 규칙 7).

## 8. 영상 분석 실제 결과 (2026-12-10)

시연 영상 파일이 아직 없어, 길목에서 쓰던 31분 여행 브이로그를 실험용 `--youtube`로 읽었습니다(Gemini가 공개 주소를 직접 읽음, 내려받지 않음). 카카오 키가 없어 지도 대조는 하지 못했고, 그래서 모든 장소가 "미확정 — 지도 검색 불가"입니다.

| 실행 | 결과 | 시간·비용(추정) |
| --- | --- | --- |
| 앞 10분, 고치기 전 | 5곳. 지나가며 간판만 보인 병원이 섞임 | 9.6초, $0.018 |
| 앞 10분, `visit` 추가 후 | 4곳, 모두 거쳐 간 곳(역·정류장·터미널). 병원은 빠짐 | 5.8초, $0.019 |
| 30분 전체(6구간) | 13곳: 들른 곳 5(시민칼국수, 성심당, 성심당 케익부띠끄, 유성온천공원 족욕체험장, 원조태평소국밥), 거쳐 간 곳 8. 구간을 넘은 같은 장소(시민칼국수 12:34·29:11)는 하나로 합쳐짐 | 16.8초, $0.057 |

- 근거 시각은 길목 타임라인 결과와 맞습니다(소정육교 간판 6:10).
- 같은 구간도 실행마다 조금 다릅니다(앞 10분에서 천안역 대신 금정역이 나온 적 있음). 정확도는 정답셋(D-1)으로 여러 번 재야 합니다.
- 정답셋이 없어 정밀도·재현율은 아직 재지 않았습니다. 위 결과는 눈으로 확인한 것입니다.

### 카카오 대조까지 (2026-12-10, 카카오 키 연결 뒤)

| 실행 | 결과 | 시간·비용(추정) |
| --- | --- | --- |
| 30분, 첫 규칙 | 11곳 모두 미확정. 같은 역의 '1호선'·'장항선' 결과를 다른 지점으로 봤고, 자막 하나로만 이름이 나온 곳은 근거 부족 | 14.0초, $0.056 |
| 30분, 규칙 조정 뒤 | 10곳 중 **5곳 확정**(금정역 4호선, 소정육교, 세종고속시외버스터미널, 유성온천역, 유성온천공원 족욕체험장). 확정 5곳 모두 카카오 주소로 맞는 장소임을 확인 | 9.2초, $0.056 |

조정한 규칙: ① 이름이 맞는 결과가 모두 500m 안에 있으면 한 장소로 봅니다. ② 영상의 지역(예: '세종')이 지도 주소와 맞으면 근거 하나로 셉니다. ③ 영상 지역 밖 결과는 뺍니다.
남은 미확정은 사용자 확인이 맞는 경우입니다: 성심당(대전 안에 본점·대전역점·DCC점 등 여러 지점), 시민칼국수(같은 이름 가게가 여러 지역에 있고 이번 읽기에서 지역이 비어 있었음).

**다음:** 팀이 찍은 시연 영상 파일로 같은 실행을 하고, 정답셋(D-1)을 만들어 정밀도를 수치로 잽니다.

## 9. 기존 길목 코드와의 관계

기존 "여기 어디야?"(YouTube 영상 동선, 화면 인식)는 그대로 두었고 테스트 66개도 그대로 통과합니다. 다만 개정안은 YouTube 주소 대신 올린 영상 파일을 쓰도록 바꿨으므로(4-4 `POST /v1/contents`), Travel 모드 시연에는 새 `travel/` 경로를 씁니다. 이름 비교(`core_name`, `names_match`)와 시각 읽기(`parse_clock`)는 기존 코드를 그대로 가져다 썼습니다.
