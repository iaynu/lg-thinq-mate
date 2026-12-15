# 개발 B 답변: 장소 데이터와 영상 장소 추출

개발 C(추천·일정)가 보낸 질문 B-2~B-7과 신규 질문의 답입니다. 2026-12-14 기준이며, 예시 호출과 수치는 이날 실제로 실행해 확인했습니다. 전체 구조는 [ROLE_B.md](ROLE_B.md)에 있습니다.

| 항목 | 상태 |
| --- | --- |
| [B-2 이름 보관](#b-2-경유지-이름의-출처) | 메모리는 가능, 파일·DB 저장은 안 됨 |
| [B-3 영상 장소 추출](#b-3-영상-장소-추출-연결) | 함수는 있음, 서버 API에는 아직 연결 전 |
| [B-4 관광공사 데이터](#b-4-관광공사-데이터) | 양평군 258곳 적재 완료 |
| [B-5 출처·사진](#b-5-출처-문구와-사진) | 조건 확인, 사진별 유형 저장됨 |
| [B-6 반경 조회·중복 제거](#b-6-반경-조회와-중복-제거) | API로 사용 가능: `GET /v1/places/nearby` |
| [B-7 동명 장소](#b-7-동명-장소) | 최대 3곳 반환 |
| [신규 외부 LLM 전송](#신규-발화를-anthropic으로-전송) | 팀 결정 필요 |

아래 예시는 모두 이 준비 코드를 전제로 합니다.

```python
from app.providers import Providers, Area, storable
from app.travel.tour import merge

providers = Providers(settings, client)   # client: httpx.AsyncClient
```

## B-2. 경유지 이름의 출처

> search_places 결과를 보관해도 되나요? 일정에 "OOO를 넣을까요?"라고 말하려고 합니다.

**말하는 데 쓰는 것은 되고, 저장은 안 됩니다.**

- `search_places()`의 `PlaceHit.name`은 요청·세션 메모리에서만 씁니다.
- 카카오 결과 중 저장할 수 있는 값은 `storable(hit)`이 주는 `place_id`, `provider`, `fetched_at`뿐입니다(R-11).
- 카카오에는 `place_id` 단건 조회가 없습니다. 일정을 저장했다가 이름을 다시 말해야 하면 저장할 수 있는 이름을 함께 남기세요.
  - 영상에서 읽은 이름: `ExtractedPlace.name`
  - 관광공사 이름: `TourPlace.name`
  - 사용자가 직접 말한 이름

## B-3. 영상 장소 추출 연결

> providers.preloaded(video_id)의 반환값, analyze가 동기 호출인지 작업 큐인지, 영상은 누가 업로드하는지 알려 주세요.

```python
providers.preloaded(video_id)        # 동기, list[PreloadedPlace], 없으면 []
await jobs.analyze(content_id)       # 끝까지 대기, list[ExtractedPlace]
job = jobs.submit(content_id)        # 즉시 반환, queued → analyzing → done | failed
```

- **`PreloadedPlace` 필드:** `video_id, name, lat, lng, t_start, t_end, registered_by, verified_on, place_id(None 가능), category`. 등록된 데이터는 아직 0건입니다.
- **`submit()`을 권합니다.** `analyze()`는 실패해도 `[]`라서 "장소 없음"과 구분되지 않습니다. `submit()`은 `on_update` 콜백이나 `jobs.get(job.id)`로 `status`와 `error`를 볼 수 있습니다.
- **작업 방식:** 별도 작업 큐가 아니라 서버 안의 `asyncio` 작업입니다. 상태가 메모리에만 있어 서버를 재시작하면 사라집니다.
- **추천에 쓸 장소:** `status`가 `confirmed`나 `user_confirmed`인 것만 씁니다.
- **업로드:** 업로드와 저장은 개발 A(M6)가 맡고, 개발 B는 `SavedContent.file_ref`를 읽기만 합니다. `POST /v1/contents`는 이 저장소에 아직 없어, 개발 A의 저장소가 준비되면 `VideoJobs`를 연결해야 합니다.
- **미정:** `video_id` 규칙. 지금은 값이 없으면 확장자를 뺀 파일 이름을 씁니다.

## B-4. 관광공사 데이터

> 지역, 항목, 건수, 좌표 포함 여부, 적재 기준일과 갱신 방법을 알려 주세요.

- **지역:** 경기도 양평군. 다른 시·군·구도 같은 명령으로 추가할 수 있습니다.
- **건수:** 관광공사 전체 306건 중 258곳. 축제·여행코스·숙박과 좌표가 없는 곳은 뺐습니다.

| `kind` | 뜻 | 곳 |
| --- | --- | --- |
| `food` | 음식점(카페 포함) | 89 |
| `attraction` | 관광지 | 80 |
| `leports` | 레포츠 | 62 |
| `culture` | 문화시설 | 20 |
| `shopping` | 쇼핑 | 7 |

- **항목:** `content_id, name, kind, address, lat, lng, image_url, image_license, modified_at, source, link, place_id, maybe_place_ids, reviewed`
- **좌표:** 258곳 모두 있습니다(WGS84).
- **없는 항목:** 영업시간, 휴무일, 주차, 전화번호. 이 데이터만으로는 조건 판정을 할 수 없습니다.
- **기준일:** 2026-12-14(`TourRegion.loaded_at`). 장소별 수정일은 `modified_at`입니다.
- **갱신:** 자동 갱신은 없고 아래 명령을 직접 실행합니다. `.env`에 `VISITKOREA_API_KEY`와 `KAKAO_REST_API_KEY`가 필요합니다.

```powershell
.venv\Scripts\python.exe backend\scripts\load_tour.py load 경기도 양평군   # 관광공사에서 다시 받기
.venv\Scripts\python.exe backend\scripts\load_tour.py link                 # 새로 생기거나 바뀐 곳을 카카오와 잇기
.venv\Scripts\python.exe backend\scripts\load_tour.py status               # 건수와 기준 시각 보기
```

## B-5. 출처 문구와 사진

> 출처 표시 문구와 사진 사용 조건을 알려 주세요.

- 데이터의 이용허락범위는 "제한 없음"입니다([공공데이터포털](https://www.data.go.kr/data/15101578/openapi.do)).
- 화면 문구는 **"출처: 한국관광공사"**와 누리집 링크를 제안합니다. 공식으로 정해진 문구가 있는지는 확인하지 못했습니다.
- 사진 조건은 `image_license`로 구분합니다([공공누리 유형](https://www.mcst.go.kr/kor/s_open/kogl/koglType.jsp?pTab=03)).

| 값 | 곳 | 조건 |
| --- | --- | --- |
| `Type1` | 60 | 출처 표시 |
| `Type3` | 169 | 출처 표시, **변경 금지** |
| 빈 값 | 29 | 사진 없음 |

- `Type3`는 잘리지 않게 `object-fit: contain`으로 보여 주고, 필터나 글자 합성은 피합니다.
- 주소는 모두 HTTPS입니다. 바깥 서버의 사진이라 안 뜰 수 있으니, 그래도 카드가 깨지지 않게 해 주세요.
- 인물·피사체의 명예나 인격권을 해치는 사용과 기업 CI·BI 사용은 금지입니다.

## B-6. 반경 조회와 중복 제거

> 목적지 반경 조회 어댑터의 모양과, 관광공사 장소와 카카오 장소가 같을 때 중복을 잇는 방법을 알려 주세요.

**HTTP API를 쓰면 됩니다.** 중복 제거, 분류 맞추기, 거리 계산, 사진 조건까지 되어 있습니다.

```
GET http://127.0.0.1:8000/v1/places/nearby?lat=37.5355&lng=127.3165&radius_m=5000&kind=attraction
```

요청 값과 응답 모양은 [API 명세](API_CONTRACT.md#travel-장소-후보)에 있습니다. 서버를 켠 뒤 `http://127.0.0.1:8000/docs`에서 바로 눌러 볼 수도 있습니다.

파이썬에서 직접 쓰려면 아래 함수를 부릅니다.

```python
area  = Area(lat=lat, lng=lng, radius_m=5000)        # 1~20,000m
hits  = await providers.nearby("attraction", area)   # 카카오, list[PlaceHit], 최대 15건
tour  = providers.tour(area, "attraction")           # 관광공사, list[TourPlace], 동기, 외부 호출 없음
spots = merge(hits, tour)                            # list[Spot], 중복 제거
```

- **`nearby`의 종류:** `attraction`, `culture`, `cafe`, `food`. 관광공사에는 `cafe`가 없고 카페도 `food`에 들어 있습니다.
- **`Spot` 필드:** `name, category, address, lat, lng, place_id, tour, maybe_same, sources`
- **같은 곳으로 보는 기준:** 이름이 같고 500m 안인 카카오 장소가 하나일 때입니다. 괄호, 띄어쓰기, 앞의 지역 이름("양평"), 뒤의 본점 표시는 무시합니다.
- **현재 결과:** 이음 184, 확인 필요 42, 카카오에서 못 찾음 32. 확인 필요한 곳은 사람이 검토할 예정이라 수치가 바뀔 수 있습니다.
- **예시:** 두물머리 5km 관광지는 카카오 15곳과 관광공사 6곳을 합쳐 20곳입니다.

추천에 쓸 때 주의할 점입니다.

1. **순위는 없습니다.** API는 가까운 순, `merge()`는 카카오가 앞입니다. 앞에서 자르지 말고 순위를 매긴 뒤 자르세요.
2. **`place_id`가 없을 수 있습니다.** API의 `id`를 키로 쓰세요(`merge()`에서는 `tour.content_id`).
3. **`maybe_same`에 있는 `place_id`와는 함께 추천하지 않습니다.** 같은 곳일 수 있습니다.
4. **`map_check`가 `not_found`인 곳은 빼는 것을 권합니다.** `merge()`에서는 `tour.link == "none"`입니다. 폐업했거나 이름이 바뀌었을 수 있습니다.
5. **분류는 `kind`를 쓰세요.** API가 두 서비스의 값을 맞춰 둡니다. `merge()`의 `category`는 카카오가 한글, 관광공사가 영어라 직접 맞춰야 합니다.
6. **`kakao`가 `fixture`이면 지어낸 예시 값입니다.** 카카오 키가 없을 때 나오니 시연 전에 `live`인지 확인하세요.

## B-7. 동명 장소

> 목적지 검색이 동명 장소 2~3곳을 돌려주나요? 서버가 "어느 쪽이요?"라고 되물으려고 합니다.

**네, 최대 3곳을 돌려줍니다.** `await providers.locate(text)`는 `list[Location]`을 주며 하나를 고르지 않습니다. 못 찾으면 `[]`입니다.

| 입력 | 결과 | 처리 |
| --- | --- | --- |
| 고성 | 강원 고성군, 경남 고성군 | 되묻기 |
| 중앙시장 | 중앙시장 2곳, 용인중앙시장 | 되묻기 |
| 두물머리 | 두물머리, 두물머리연핫도그, 공용주차장 | 두물머리로 확정 |

"두물머리"처럼 이름이 비슷한 다른 곳도 섞이므로 아래처럼 처리하기를 권합니다.

```python
found = await providers.locate(text)
exact = [x for x in found if x.name == text]
if not found:          ...  # 못 찾음, 다시 묻기
elif len(found) == 1:  ...  # found[0] 사용
elif len(exact) == 1:  ...  # exact[0] 사용
else:                  ...  # "어느 쪽이요?" (name과 address로 구분)
```

같은 이름이 3곳보다 많으면 나머지는 빠지므로 "다른 곳"이라는 답도 받아 주세요.

## 신규. 발화를 Anthropic으로 전송

> 사용자 발화를 외부 LLM(Anthropic)으로 보내는 것이 K-02(개인정보 비저장) 범위에 맞나요?

**개발 B가 혼자 정할 수 없어 팀 결정이 필요합니다.**

- 개발 B의 코드와 문서에서 K-02는 "외부 서비스는 창구 하나로만 호출"입니다. "개인정보 비저장"과 뜻이 다르니 기획 원문을 먼저 확인해 주세요.
- 이 저장소에 Anthropic 호출은 없습니다. 음성 대화는 OpenAI, 영상 분석은 주로 Gemini를 씁니다.
- Anthropic 공식 문서상 API 데이터는 허락 없이 학습에 쓰이지 않습니다.
- 보관 안내는 문서마다 다릅니다. [개발 문서](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention)는 "기본적으로 보관하지 않음, 일부 모델은 30일", [개인정보 안내](https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data)는 "30일 안에 삭제"입니다. 최대 30일 보관된다고 보고 판단하는 편이 안전합니다.

| 정할 것 | 개발 B 제안 |
| --- | --- |
| 전송 범위 | 해당 문장만. 음성 원본과 전체 대화는 제외 |
| 개인정보 | 이름, 연락처, 집 주소는 보내기 전에 제거 |
| 우리 쪽 로그 | 원문은 남기지 않고 시각, 성공 여부, 토큰 수만 |
| 호출 위치 | 서버의 한 모듈에서만, 키는 `.env` |

## 개발 C에게 확인받을 것

1. `GET /v1/places/nearby`의 응답 필드가 추천에 충분한가요?
2. `place_id`가 없는 관광공사 장소도 후보에 넣나요?
3. 영업시간은 관광공사의 소개정보 API로 더 받아야 하나요, 팀이 직접 확인한 값(`providers.team_fact`)만 쓰나요?
