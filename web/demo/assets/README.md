# travel.html 화면 자료

팀원 UI 시제품(「LG AI Mate UI 화면 (261216)」)에 들어 있던 자료를 그대로 옮겼습니다.

| 파일 | 내용 | 비고 |
|---|---|---|
| `mate/*.webp` | 메이트 캐릭터 표정 7장(idle·listen·speak는 0 = 기본, 1 = Travel 모자, sleep0) | 시제품 그림 |
| `slogan.png` | 홈 카드의 "Life's Good." 글자 | 시제품 그림(LG 브랜드) |
| `fonts/PretendardVariable.woff2` | Pretendard Variable | SIL Open Font License 1.1(아래 고지), <https://github.com/orioncactus/pretendard> |

장소 사진은 `places/<place_id>.jpg`(`tour-<contentid>.jpg`)로 둡니다(`places/README.md`, `../README.md` 참고). 사진 파일은 저장소에 올리지 않습니다.

## 라이선스 고지

시연 화면(`web/demo`)이 함께 내보내는 남의 자료와 그 라이선스입니다. 원문은 `licenses/`에 있습니다.

| 자료 | 파일 | 저작권 | 라이선스 |
|---|---|---|---|
| 지도 자료(도로·물·공원 선, 지명) | `../map-data.json` | © OpenStreetMap contributors | Open Database License 1.0(ODbL), <https://www.openstreetmap.org/copyright> |
| 글꼴 Pretendard Variable | `fonts/PretendardVariable.woff2` | Copyright (c) 2021, Kil Hyung-jin, with Reserved Font Name 'Pretendard'. Source(Adobe)·Inter·M PLUS 1의 저작권 줄은 원문 | SIL Open Font License 1.1, `licenses/Pretendard-OFL.txt` |
| 아이콘 Lucide(60개 중 필요한 모양만) | `../icons.js` | Copyright (c) 2026 Lucide Icons and Contributors. Feather에서 온 15개는 Copyright (c) 2013-present Cole Bemis | ISC License(Feather에서 온 15개는 MIT), `licenses/Lucide-ISC.txt` |

- 지도 자료: 팀원 UI 시제품(261216)이 OpenStreetMap 자료에서 경주·울산·양산·경산·밀양·청도 범위를 뽑은 것을 그대로 옮겼습니다(`../map.js` 머리말). OpenStreetMap 자료를 가공한 데이터베이스이므로 ODbL 1.0을 따르고, 내보낼 때 "© OpenStreetMap contributors"와 ODbL을 함께 적습니다. 화면 오른쪽 아래 표기는 지금 "© OpenStreetMap · OpenFreeMap"입니다. 시제품이 OpenFreeMap 타일에서 뽑았다면 OpenFreeMap·OpenMapTiles 표기도 필요할 수 있습니다(시제품 담당에게 출처 확인 필요).
- Pretendard: 글꼴 파일을 고치지 않고 그대로 씁니다. 글꼴만 따로 팔지 않고, 고친 글꼴에 'Pretendard' 이름을 쓰지 않는 조건입니다.
- Lucide: `icons.js`는 아이콘 모양(SVG 경로)만 옮긴 것입니다. 저작권 줄과 허락 문구를 `licenses/Lucide-ISC.txt`로 함께 둡니다.
- `mate/*.webp`·`slogan.png`는 시제품 그림(LG 브랜드)이고 위 오픈 라이선스가 아닙니다. 팀 시연 밖으로 내보내기 전에 확인합니다.
