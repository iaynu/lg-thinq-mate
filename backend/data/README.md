# 사전 적재 장소(C-11)

`preloaded_places.json`은 영상 분석이 실패하거나 확정된 곳이 없을 때 대신 쓰는 장소 목록입니다. 지금은 비어 있습니다.
시연 영상을 정한 뒤 팀이 영상을 직접 보고 채웁니다. 한 줄의 모양은 아래와 같습니다.

```json
{"video_id": "yangpyeong_01", "name": "장소 이름", "lat": 37.0, "lng": 127.0,
 "t_start": 42, "t_end": 58, "registered_by": "등록자", "verified_on": "2026-12-15",
 "place_id": "카카오 장소 id(선택)", "category": "카페"}
```

- `video_id`는 영상 파일 이름에서 확장자를 뺀 값입니다(`yangpyeong_01.mp4` → `yangpyeong_01`).
- 좌표는 지도에서 직접 확인한 값을 넣습니다. 짐작한 값은 넣지 않습니다.
- 봉인한 영상 정답셋(30%)의 영상은 넣지 않습니다. `python scripts/eval_video.py --check`가 이를 검사합니다.

# 데모 지역 실사 팀 확인값(개정안 5장 9번)

`team_survey.json`은 시연 경로 주변 후보 약 30곳의 영업시간·주차를 팀이 직접 확인해 적는 파일입니다. 지금은 비어 있습니다.
`providers.team_fact(place_id)`가 읽어 `source="team_survey"`와 확인 날짜를 함께 돌려주므로, 화면에서 API 조회값과 구분해 표시할 수 있습니다.

```json
{"place_id": "카카오 장소 id", "name": "장소 이름",
 "hours": {"mon": null, "tue": "10:00-18:00", "sat": "10:00-19:00"},
 "parking": "free", "note": "주차 20대", "verified_by": "확인한 사람", "verified_on": "2026-12-15"}
```

- `hours`: 요일은 `mon`~`sun`. `null`은 휴무, 적지 않은 요일은 "모름"입니다. 모르는 값은 채우지 않습니다.
- `parking`: `free`(무료), `paid`(유료), `none`(없음), `unknown`(모름).
- 영업 중인지, 마감 전에 도착하는지는 개발 C(M4)가 판정합니다. 이 파일은 값만 줍니다.

# 관광공사 장소(tour_places.json)

`python scripts/load_tour.py load 경기도 양평군`을 실행하면 갱신됩니다. 손으로 고치지 않습니다. 지금은 양평군 258곳이 들어 있습니다.

- 출처: 한국관광공사 국문 관광정보 서비스([공공데이터포털](https://www.data.go.kr/data/15101578/openapi.do)), 이용허락범위 제한 없음
- 넣는 종류: 관광지, 문화시설, 레포츠, 쇼핑, 음식점. 축제·여행코스·숙박과 좌표가 없는 곳은 뺍니다.
- `loaded_at`: 적재 시각. `modified_at`: 관광공사가 그 장소를 마지막으로 고친 날
- `place_id`, `maybe_place_ids`: 카카오에서는 ID만 남깁니다.
