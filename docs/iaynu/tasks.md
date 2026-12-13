# 개발 A 작업 진행표 (2026-12-10 기준)

| # | 작업 | 담당 | 상태 | 완료 기준 | 막힌 점 |
|---|---|---|---|---|---|
| 0 | 빠진 API 모델·턴 응답 방식·Codex 지적 2건 반영 | Fable → Sonnet | PR #3 올림, 팀 승인 대기 | 권장안 반영, pytest 8개 통과 | 팀원 1명 승인 필요. Codex 지적 4건 반영해 push, 업로드 코드는 core-server에 커밋(push 전) |
| 1 | 서버 뼈대 (REST, WS, 오류 형식, 지표 기록) | Sonnet | 완료 (커밋, 50개 통과, push 전) | 서버 실행, 모든 API 응답의 스키마·`contract_version` 테스트 통과 | `INSUFFICIENT_CANDIDATES`, `input_mode` 없는 호출 기록 방식, CORS 미정 |
| 2 | 모듈 stub, 계약 자동 생성 | Sonnet | 완료 (커밋, 92개 통과, push 전, `feat/iaynu/module-stubs`) | stub 시그니처가 4-5와 일치, `openapi.json`·`types.ts`·`events.ts` 생성 | Geometry·ProposalDraft·M7 반환값 등 B·C 확정 필요. 4번과 합친 뒤 계약 재생성 필요. API 응답은 아직 고정 데이터 |
| 3 | 브리지 계약, 가짜 브리지 (`feat/iaynu/voice-bridge`) | Sonnet | 완료 (커밋 `7459f68`, push 전) | `bridge.d.ts`·`fake-bridge.js`·`BRIDGE.md`, K-03 순서 재현 | 실제 브라우저·`pickVideo()` 파일 창은 미확인. `pickVideo()` 반환 모양, `error_code` 목록, `stt_final` 뒤 청취 유지 여부 확정 필요. 계약 생성 스크립트(2번)가 `bridge.d.ts`를 덮지 않게 해야 함 |
| 4 | 턴 취소, 승인 게이트, 중복 요청 처리 | Opus → Fable | 완료 (커밋, 956개 통과, push 전) (318개 통과, `feat/iaynu/approval-gate`) | 늦은 응답·중복 승인·동시 요청 테스트 통과 | stub과 합침(`feat/iaynu/day1-integration`, 999개 통과, 커밋 완료). M4·M5 STUB_MODE는 추천·일정에 아직 미반영. 한 턴 안의 연속 계산(조건 변경→추천)은 대화 파이프라인 연결 때 결정 |
| 5 | 발화 골든셋, 팀 공지문 초안 (`test/iaynu/golden-set`) | Hiku | 초안 완료(미커밋, 90개·18의도) | 의도별 5개, 공지 10줄 이내, 골든셋 A 확인 | 골든셋 A 확인 필요. 슬롯 키 이름 Hiku가 임시로 정함. 공지문은 merge 전 내용이라 갱신 필요 |
| 6 | 팀 공유 전 검토 | Fable | 검토 완료, 수정 6건과 Codex 지적 3건 반영, PR #4(`9ffd9d2`) push 완료, merge 대기 | "공유 전 필수 수정" 0건 | 5번(골든셋·공지)은 검토 대상에서 제외 |

## 2일차

| # | 작업 | 담당 | 상태 | 완료 기준 | 막힌 점 |
|---|---|---|---|---|---|
| 1 | 대화 파이프라인 설계 권장안 | Fable | 진행 중 | 권장안과 이유 | |
| 2 | 계약 정리 (`feat/iaynu/contract-cleanup`) | Sonnet | 완료 (미커밋, 1015개 통과) | 계약 1.2.0, 재생성 일치 | 커밋 A 확인 대기 |
| 7 | Android 셸 골격 (`feat/iaynu/android-shell`) | Sonnet | 완료 (미커밋, APK 빌드 확인) | 빌드·브리지 연결 | 실기기 STT·영상 선택 미확인 |
| 8 | S1·S2 실험 절차서 (`docs/iaynu/s1s2-sheet`) | Hiku | 대기 | 체크리스트 | A가 Hiku 대화에서 직접 지시해야 시작 |

## 3일차 (12-13, 상세 기록은 milestones.md)

| # | 작업 | 담당 | 상태 | 완료 기준 | 막힌 점 |
|---|---|---|---|---|---|
| 9 | 파이프라인 단위 2·3-A·3-B1·3-B2·3-B3 (PR #14~#18) | Opus, Fable 검토 | 완료·merge (서버 1417개 통과) | 승인 경로, 질문 유효 조건, 조건 반영, 추천 응답, 엔진 스레드 | |
| 10 | 후보 표시값 계약(Candidate.place, travel_min) | Sonnet, Fable | 대기 | 계약 1.4, 생성 파일 일치 | 개발 C·B 답변 대기(team-questions.md) |
| 11 | 진짜 엔진 연결 전 안전장치(전용 스레드 풀, REST 제한 시간) | Opus | 분담안 승인 대기 | 멈춘 호출이 쌓여도 정상 요청 성공 | |
| 12 | 3-B4, 단위 4, 단위 5·6 | Opus, Fable | 선행 작업 대기 | 보고서 8번 표 참고 | LLM 모델·키 미정 |
| 13 | 계약 1.4 묶음 (PR #23, merge 완료) | Opus, Fable 검토 | 완료 (서버 1522개 통과) | 모드·목적지·질문 보기·후보 출처 계약, 생성물 일치 | 개발 B·C·UI 확인 |
| 14 | 서버 ① 세션·모드 | Sonnet | 분담안 승인 대기 | `set_mode`·`start_travel` 처리, 모드 검사, 동등성 테스트 틀 | |
| 15 | 3-B4 질문 유효 시간 등 | Opus | 분담안 승인 대기 | 처음 물은 시각 상속, destination_choice 조건 버전 | |
