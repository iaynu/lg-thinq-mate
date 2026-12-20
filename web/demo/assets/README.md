# travel.html 화면 자료

팀원 UI 시제품(「LG AI Mate UI 화면 (261216)」)에 들어 있던 자료를 그대로 옮겼습니다.

| 파일 | 내용 | 비고 |
|---|---|---|
| `mate/*.webp` | 메이트 캐릭터 표정 7장(idle·listen·speak는 0 = 기본, 1 = Travel 모자, sleep0) | 시제품 그림 |
| `../mates.js` | 메이트 캐릭터 4종(Travel·Content·Care·ThinQ)의 몸·다리·팔·옆·뒤 그림(webp)과 눈 위치. S1·S2·S15에서 씀 | 디자인 기준 UI.html의 `window.LG_MATES`를 고치지 않고 옮김. 시제품 그림 |
| `moods/*.jpg` | 기분 카드 5장 배경 사진(rest·food·culture·nature·any). UI 시제품(UI.html) 사진, 주인 사용 허락 2026-12-20 | 긴 변 1000px 이하로 줄인 JPEG. 시제품 사진 |
| `slogan.png` | 홈 카드의 "Life's Good." 글자 | 시제품 그림(LG 브랜드) |
| `fonts/PretendardVariable.woff2` | Pretendard Variable | SIL Open Font License 1.1(아래 고지), <https://github.com/orioncactus/pretendard> |

장소 사진은 `places/<place_id>.jpg`(`tour-<contentid>.jpg`)로 둡니다(`places/README.md`, `../README.md` 참고). 사진 파일은 저장소에 올리지 않습니다.

## 라이선스 고지

시연 화면(`web/demo`)이 함께 내보내는 남의 자료와 그 라이선스입니다. 원문은 `licenses/`에 있습니다.

| 자료 | 파일 | 저작권 | 라이선스 |
|---|---|---|---|
| 지도 자료(도로·물·공원 선, 지명) | `../map-data.json` | © OpenStreetMap contributors. OpenFreeMap © OpenMapTiles Data from OpenStreetMap | Open Database License 1.0(ODbL), <https://opendatacommons.org/licenses/odbl/1-0/>, <https://www.openstreetmap.org/copyright> |
| 글꼴 Pretendard Variable 1.309 | `fonts/PretendardVariable.woff2` | `licenses/Pretendard-OFL.txt` 머리 줄(Kil Hyung-jin·Adobe·Inter·M+ FONTS). 글꼴 파일 안: Copyright © 2023 Kil Hyung-jin | SIL Open Font License 1.1, `licenses/Pretendard-OFL.txt` |
| 아이콘 Lucide(필요한 60개 모양만) | `../icons.js` | Copyright (c) for portions of Lucide are held by Cole Bemis 2013-2026 as part of Feather (MIT). All other copyright (c) for Lucide are held by Lucide Contributors 2026. | ISC License(Feather에서 온 부분은 MIT), `licenses/Lucide-ISC.txt` |

- 지도 자료: 팀원 UI 시제품(261216)이 OpenStreetMap 자료에서 경주·울산·양산·경산·밀양·청도 범위를 뽑은 것을 그대로 옮겼습니다(`../map.js` 머리말). OpenStreetMap 자료를 가공한 데이터베이스이므로 ODbL 1.0을 따르고, 내보낼 때 "© OpenStreetMap contributors"와 ODbL을 함께 적습니다. 화면 표기가 OpenFreeMap을 적고 있어 OpenFreeMap 권장 표기("OpenFreeMap © OpenMapTiles Data from OpenStreetMap")도 위 표에 함께 둡니다. 화면 오른쪽 아래 표기(`../map.js`)는 지금 "© OpenStreetMap · OpenFreeMap" 그대로입니다. 시제품이 실제로 어느 타일에서 뽑았는지는 시제품 담당에게 확인이 필요합니다.
- Pretendard: 글꼴 파일을 고치지 않고 그대로 씁니다. 글꼴만 따로 팔지 않고, 고친 글꼴에 'Pretendard' 이름을 쓰지 않는 조건입니다.
- Pretendard 원문(`licenses/Pretendard-OFL.txt`)은 upstream 저장소 orioncactus/pretendard의 `LICENSE`를 고치지 않고 옮긴 것입니다(커밋 0189074, 2024-04-21 "Add missing copyright notices to license", 지금 main과 같음). 쓰는 글꼴은 v1.3.9(글꼴 파일 name 테이블: "Copyright © 2023 Kil Hyung-jin", "Version 1.309")인데, v1.3.9 태그의 `LICENSE`에는 머리 줄이 "Copyright (c) 2021, Kil Hyung-jin (https://github.com/orioncactus/pretendard), with Reserved Font Name Pretendard." 하나뿐입니다. Source(Adobe)·Inter·M PLUS 1 줄은 그 뒤 upstream이 빠진 고지로 보탠 것이라 함께 둡니다. 허락 문구(OFL 1.1 본문)는 두 판이 같습니다.
- Lucide: `icons.js`는 아이콘 모양(SVG 경로)만 옮긴 것입니다. 저작권 줄과 허락 문구는 시제품이 쓴 lucide-react 0.564.0의 `LICENSE`를 고치지 않고 `licenses/Lucide-ISC.txt`로 옮겼습니다. MIT가 걸리는 범위는 원문 그대로 "portions derived from Feather"입니다.
- 참고: Lucide 저장소의 `LICENSE`(<https://github.com/lucide-icons/lucide/blob/main/LICENSE>)에는 Feather에서 온 아이콘 목록이 있습니다. `icons.js`의 60개 중 그 목록에 있는 것은 arrow-left, check, chevron-left, chevron-right, clock, compass, corner-up-left, minus, moon, music, navigation, plus, search, square, x(15개)입니다. 이 목록은 찾아보기용이고 MIT 범위는 위 원문을 따릅니다.
- `mate/*.webp`·`slogan.png`·`../mates.js`는 시제품 그림(LG 브랜드)이고 위 오픈 라이선스가 아닙니다. 팀 시연 밖으로 내보내기 전에 확인합니다.
