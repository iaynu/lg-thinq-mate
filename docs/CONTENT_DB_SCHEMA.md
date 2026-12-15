# 콘텐츠 DB 스키마

콘텐츠 DB는 **영상 분석을 쓸 수 없을 때의 대비책**입니다. 기본 흐름은 CSV 없이 영상을 직접 분석합니다. [영상 분석 구조](VIDEO_AGENT_ARCHITECTURE.md)

## 지금 들어 있는 데이터

**팀 콘텐츠 CSV는 프로젝트 안에 없었습니다.** 지금 인덱스는 기능 확인용 **표본**(`content_db/sample/yangpyeong_sample.csv`)으로 만들었습니다. 공개 영상 1편의 제목에 나온 장소 2곳(세미원, 두물머리)만 담고 있으며 화면에도 "표본 데이터"라고 표시됩니다. 팀 CSV를 받으면 `content_db/raw/`에 넣고 아래 순서로 다시 만듭니다.

## 폴더

```text
content_db/
  raw/         팀 CSV 원본과 사용 권한이 있는 영상 파일(읽기만 함)
  sample/      기능 확인용 표본 CSV
  processed/   content_index.json, review.json, localization_cache.json, failures.jsonl
  clips/       권한 있는 영상에서 만든 구간 영상
  thumbnails/  권한 있는 영상에서 만든 장면 이미지
experiments/results/   실험 A·B 결과와 실시간 분석 로그
```

## CSV에 필요한 컬럼

한 행이 "영상 하나에 나온 장소 하나"입니다. 컬럼 이름은 영어·한글 별칭을 자동으로 찾고, 못 찾으면 `--map place_name=상호`처럼 지정합니다.

| 항목 | 필수 | 인식하는 이름 예시 | 비고 |
| --- | --- | --- | --- |
| 영상 | 예(하나 이상) | `video_url`, `영상링크`, `video_id`, `영상파일` | YouTube 주소·ID 또는 영상 파일 |
| 장소명 | 예 | `place_name`, `장소명`, `상호명` | 비어 있으면 건너뛰고 보고 |
| 영상 제목, 길이 | 권장 | `영상제목`, `영상길이` | 길이가 없으면 `--duration 13:23`으로 지정 |
| 지역, 카테고리 | 권장 | `지역`, `카테고리` | 같은 이름의 장소를 가리는 데 사용 |
| 주소, 위도, 경도 | 선택 | `주소`, `위도`, `경도` | 없으면 비워 두고 조회 시점에 카카오로 확인 |
| 시작, 종료 | 선택 | `시작시간`, `종료시간` | 있으면 Gemini를 부르지 않고 사용 |
| 사진, 사진 출처 | 선택 | `사진url`, `사진출처` | 참고 사진으로 표시 |
| 영상 권한 | 파일 영상만 | `영상권한` | 비어 있으면 클립을 만들지 않음 |

인코딩은 UTF-8, CP949, BOM이 있는 UTF-16을 지원합니다. 원본 CSV에는 쓰지 않습니다.

## content_index.json

`build_content_index.py`가 만듭니다. 최상위는 `schema_version`, `dataset`, `videos`, `places`, `scenes`입니다.

| 묶음 | 필드 |
| --- | --- |
| `dataset` | `kind`(`csv`/`sample`/`mock`), `source`, `sha256`, `built_at` |
| `videos[]` | `content_id`, `video_id`, `video_url`, `video_title`, `duration_sec`, `source_type`(`youtube`/`file`), `file_path`, `rights` |
| `places[]` | `place_id`, `place_name`, `region`, `category`, `address`, `latitude`, `longitude`, `kakao_place_id`, `description`, `photo_url`, `photo_credit` |
| `scenes[]` | `scene_id`, `video_id`, `place_id`, `start_sec`, `end_sec`, `thumbnail_sec`, `thumbnail_path`, `clip_path`, `visual_evidence`, `confidence_level`, `status`, `localized_by` |

한 장소가 여러 장면을, 한 영상이 여러 장소를 가질 수 있습니다. 카카오 조회 결과는 장소 ID만 저장합니다. `address`와 좌표에는 CSV에 있던 값만 들어갑니다.

## review.json과 검수 상태

사람의 검수 결과를 `scene_id`별로 따로 보관합니다(`status`, `start_sec`, `end_sec`, `thumbnail_sec`, `note`, `reviewed_at`). 인덱스보다 우선하며, 인덱스를 다시 만들어도 검수한 장면은 지워지지 않습니다.

| 상태 | 뜻 | 카드 표시 |
| --- | --- | --- |
| `pending` | AI나 CSV의 시간, 사람이 아직 확인하지 않음 | 안 함 |
| `verified` | 사람이 장면과 시간을 확인 | 함 |
| `rejected` | 쓰지 않기로 함 | 안 함 |
| `not_found` | 영상에서 장소를 찾지 못함 | 안 함 |

`confidence_level`은 AI가 스스로 매긴 확신일 뿐 정확도가 아닙니다.

## 구간 규칙

- 0초 이상이고, 종료가 시작보다 뒤이며, 영상 길이를 넘지 않습니다.
- 목표는 15초이고 최대 20초입니다. 장소가 15초보다 짧게 보이면 보이는 만큼만 담습니다. 억지로 늘리지 않습니다.
- 대표 이미지 시각은 구간 안에 있어야 합니다.
- 규칙에 어긋나면 검수 완료로 저장되지 않습니다.

## 만드는 순서

프로젝트 루트에서 실행합니다.

```powershell
# 1. CSV 구조, 결측치, 중복, 영상별 장소 수 확인(무료)
.\.venv\Scripts\python.exe backend\scripts\inspect_content_db.py

# 2. 대상과 예상 비용 확인(무료)
.\.venv\Scripts\python.exe backend\scripts\build_content_index.py --dry-run

# 3. 첫 영상 하나 구축(Gemini 유료 호출)
.\.venv\Scripts\python.exe backend\scripts\build_content_index.py

# 4. 길목 화면에서 영상 선택 → '장면 검수' → 구간 재생으로 확인 → 검수 완료
```

- 기본은 영상 하나, 장소 최대 5곳입니다. 전체는 `--all`, 특정 영상은 `--video 영상ID`를 씁니다.
- 예상 비용이 $0.10을 넘으면 `--yes` 없이는 실행되지 않습니다.
- 같은 질문은 캐시를 쓰므로 다시 과금되지 않습니다. 새로 찾으려면 `--refresh`를 붙입니다.
- 표본으로 시험하려면 `--csv content_db\sample\yangpyeong_sample.csv`를 붙입니다.

## 권한 있는 영상 파일의 클립

팀이 직접 촬영했거나 사용 허락을 받은 영상 파일만 대상입니다. YouTube 영상은 내려받지 않습니다.

```powershell
winget install --id Gyan.FFmpeg -e      # 설치 뒤 터미널을 새로 엽니다
.\.venv\Scripts\python.exe backend\scripts\generate_clips.py
```

CSV에 `영상파일`과 `영상권한`을 채우고, 파일은 `content_db/raw/`에 둡니다. 검수 완료된 장면만 만듭니다.
