# 녹화 응답(fixture)

키 없이 `providers/`를 테스트할 때 쓰는 응답입니다. 파일 하나가 함수 하나이고, `request`가 같으면 `response`를 돌려줍니다.

| 파일 | 함수 |
| --- | --- |
| `search_places.json` | 키워드 장소 검색 |
| `locate.json` | 목적지 말 → 좌표 후보(C-12) |
| `nearby.json` | 목적지 주변 여행지(C-12) |
| `route_matrix.json` | 이동 시간·거리 |
| `weather.json` | 날씨 |

지금 들어 있는 값은 **모두 지어낸 예시**입니다(`fx-`로 시작하는 place_id, "예시" 이름과 주소). 실제 양평 장소가 아닙니다.
지역 좌표(`locate.json`)도 테스트용 근삿값입니다.

실제 응답으로 바꾸려면 `.env`에 `PROVIDERS_MODE=record`와 `KAKAO_REST_API_KEY`를 넣고 같은 요청을 한 번 부르면 이 폴더에 저장됩니다.
카카오 로컬 결과를 파일로 남겨도 되는지는 약관 확인이 먼저입니다(R-11). 확인 전에는 예시 값만 커밋하세요.
