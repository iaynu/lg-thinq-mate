# 브랜치·worktree 정리 후보 목록 (삭제 안 함)

> 조사 전용 문서입니다. 아무것도 삭제·이동·push하지 않았습니다. 기준일 2027-01-01, 기준은 GitHub PR 상태입니다(squash 병합이라 `git branch --merged`는 과소 집계).
> 팀원(doosh2311, danizuriyurimii, 이은지(dmsji746-ctrl), seoseongmin1) 브랜치는 삭제 후보에 넣지 않았습니다.

## 0. 정리 실행 결과 (2027-01-01)

아래 목록 중 사전 재검증(PR 병합/닫힘, 열린 PR·보호 브랜치 아님, 작성자 iaynu, 미커밋·미푸시 없음)을 통과한 항목만 삭제했습니다. `git worktree remove --force`는 쓰지 않았습니다. 삭제 전 커밋 해시 스냅샷: `docs/iaynu/branch-cleanup-snapshot-2027-01-01.txt` (복구: `git branch <이름> <해시>`).

| 구분 | 대상 | 삭제 | 건너뜀/실패 |
|---|---|---|---|
| 원격 브랜치 | 132 | 131 | 1 (`fix/iaynu/split-two-values`: 이미 원격에 없음) |
| worktree | 157 | 146 | 11 (아래) |
| 로컬 브랜치 | 146(삭제된 worktree의 것) | 146 | 0 |

- 삭제 후 남은 원격 브랜치: 19개 (열린 PR 5, 팀원 12 등). worktree 42, 로컬 브랜치 162.
- 건너뜀 11건: `git worktree remove`가 "Permission denied"로 실패했고, 이후 git 등록은 해제됐으나 빈 폴더가 다른 프로세스에 잠겨 있어(Device or resource busy) 삭제하지 못했습니다. 해당 로컬 브랜치 11개는 남겨 두었습니다. 폴더 삭제는 잠근 프로세스(에디터/터미널) 종료 후 수동으로 하면 됩니다.

| worktree 폴더 (workspaces/lg-thinq-mate/) | 남은 로컬 브랜치 |
|---|---|
| nlu-likely-confirm | feat/iaynu/nlu-likely-confirm |
| places216 | feat/iaynu/places216 |
| places216-docs | docs/iaynu/places216-notes |
| places64 | feat/iaynu/places64 |
| presentation-polish | fix/iaynu/presentation-polish |
| question-touch-expiry | fix/iaynu/question-touch-expiry |
| reject-parity | feat/iaynu/reject-parity |
| slack-min | feat/iaynu/slack-min |
| state-snapshot | feat/iaynu/state-snapshot |
| test-stabilize | fix/iaynu/test-stabilize |
| trip-summary-fields | feat/iaynu/trip-summary-fields |

이하는 삭제 전 조사 기록입니다.

## 요약

| 구분 | 개수 |
|---|---|
| 원격 브랜치 전체(origin/main 제외) | 148 |
| 원격 삭제 후보(본인, 병합/닫힘 PR) | 132 (병합 121, 닫힘 11) |
| 원격 보존(열린 PR) | 5 |
| 원격 판단 필요(PR 없음) | 7 (모두 팀원 작성) |
| 원격 팀 확인 목록 | 12 (판단 필요 7 + 열린 PR 1 + 병합 PR 4) |
| 로컬 worktree / 로컬 브랜치 | 198 / 306 |

## 1. 원격 브랜치

### 1-1. 삭제 후보 (132개, 본인 브랜치, PR 병합/닫힘)

| 브랜치 | PR | 상태 | 마지막 커밋 | 작성자 |
|---|---|---|---|---|
| docs/iaynu/pm-tasks | #46 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/contract-1-5 | #49 | 병합 | 2026-12-14 | iaynu |
| test/iaynu/llm-eval | #50 | 병합 | 2026-12-14 | iaynu |
| fix/iaynu/llm-probe | #51 | 병합 | 2026-12-14 | iaynu |
| feat/iaynu/llm-schema33 | #52 | 병합 | 2026-12-14 | iaynu |
| test/iaynu/golden-choices | #53 | 병합 | 2026-12-14 | iaynu |
| feat/iaynu/llm-plain-json | #54 | 병합 | 2026-12-14 | iaynu |
| feat/iaynu/contract-1-5-1 | #55 | 병합 | 2026-12-14 | iaynu |
| feat/iaynu/merge-dev-c | #56 | 병합 | 2026-12-14 | iaynu |
| feat/iaynu/contract-1-5-2 | #58 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/tts-test-kit | #59 | 닫힘 | 2026-12-16 | iaynu |
| feat/iaynu/server-7-revise | #60 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/server-8-drive | #61 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/android-stt | #62 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/stt-server | #63 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/server-5-modes | #64 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/server-6-ui-actions | #65 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/server-3-destination-voice | #66 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/rules-more | #67 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/server-3-ask-questions | #68 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/demo-scenario-test | #69 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/server-7b-revise | #70 | 닫힘 | 2026-12-15 | iaynu |
| feat/iaynu/tts-server | #71 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/prep-voice | #72 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/llm-prompt-cleanup | #73 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/rules-audit | #74 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/dest-negation | #75 | 병합 | 2026-12-15 | iaynu |
| docs/iaynu/contract-speech-text | #76 | 병합 | 2026-12-15 | iaynu |
| docs/iaynu/speech-responses-text | #77 | 병합 | 2026-12-15 | iaynu |
| fix/iaynu/eval-timeout | #78 | 병합 | 2026-12-15 | iaynu |
| fix/iaynu/eval-error-triage | #79 | 병합 | 2026-12-15 | iaynu |
| docs/iaynu/docs-sync-1215 | #80 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/llm-keepalive | #81 | 병합 | 2026-12-15 | iaynu |
| fix/iaynu/eval-followup-end-trip | #84 | 병합 | 2026-12-15 | iaynu |
| fix/iaynu/llm-timeout-probe | #85 | 병합 | 2026-12-15 | iaynu |
| feat/iaynu/tts-openai | #86 | 병합 | 2026-12-16 | iaynu |
| feat/iaynu/depart-09 | #87 | 병합 | 2026-12-16 | iaynu |
| feat/iaynu/eval-v2 | #88 | 병합 | 2026-12-16 | iaynu |
| feat/iaynu/region-fixture | #89 | 병합 | 2026-12-16 | iaynu |
| docs/iaynu/llm-docs-1216 | #90 | 병합 | 2026-12-16 | iaynu |
| feat/iaynu/prep-flow | #91 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/name-pick | #92 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/themes | #93 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/ui-connect | #94 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/tts-sentence | #95 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/tts-stage3 | #96 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/tts-stage4 | #97 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/places-16 | #98 | 닫힘 | 2026-12-17 | iaynu |
| feat/iaynu/places-16-data | #99 | 병합 | 2026-12-17 | iaynu |
| fix/iaynu/tts-announce-wait | #100 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/place-aliases | #101 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/tts-script-texts | #102 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/places-photos | #103 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/script-align | #104 | 병합 | 2026-12-17 | iaynu |
| fix/iaynu/ui-demo-polish | #105 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/sim-freeze | #106 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/ui-scene08 | #107 | 병합 | 2026-12-17 | iaynu |
| test/iaynu/holdout-danger-pipeline | #108 | 병합 | 2026-12-17 | iaynu |
| fix/iaynu/home-button | #109 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/contract-1-6 | #110 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/mate-home-hello-ending | #111 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/contract-1-6-review | #112 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/u3-tv-u6-advisory | #113 | 병합 | 2026-12-17 | iaynu |
| feat/iaynu/mood-photos | #137 | 병합 | 2026-12-20 | iaynu |
| feat/iaynu/nlu-likely-confirm | #147 | 닫힘 | 2026-12-20 | iaynu |
| feat/iaynu/places216-all | #157 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/places216-scene | #158 | 병합 | 2026-12-21 | iaynu |
| docs/iaynu/milestones-update | #159 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/unify-spec-216 | #160 | 병합 | 2026-12-21 | iaynu |
| fix/iaynu/qa-recheck | #161 | 병합 | 2026-12-21 | iaynu |
| fix/iaynu/announce-tts | #162 | 병합 | 2026-12-21 | iaynu |
| docs/iaynu/demo-day | #163 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/llm-stability | #164 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/tts-pregen-enumerate | #165 | 병합 | 2026-12-21 | iaynu |
| fix/iaynu/prep-answers | #166 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/llm-unified-bat | #167 | 병합 | 2026-12-21 | iaynu |
| docs/iaynu/deploy-aws | #168 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/nlu-stt-assist | #169 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/rules-coverage | #170 | 병합 | 2026-12-21 | iaynu |
| docs/iaynu/morning | #171 | 병합 | 2026-12-21 | iaynu |
| fix/iaynu/end-trip-rule | #172 | 병합 | 2026-12-21 | iaynu |
| docs/iaynu/start-phrase | #173 | 병합 | 2026-12-21 | iaynu |
| fix/iaynu/start-phrases | #174 | 병합 | 2026-12-21 | iaynu |
| fix/iaynu/rules-misses | #175 | 병합 | 2026-12-21 | iaynu |
| fix/iaynu/rules-misses-prep | #176 | 닫힘 | 2026-12-21 | iaynu |
| fix/iaynu/rules-misses-edit | #177 | 닫힘 | 2026-12-21 | iaynu |
| fix/iaynu/rules-misses-barge | #178 | 병합 | 2026-12-21 | iaynu |
| docs/iaynu/rules-coverage-fix | #179 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/remove-stop-rerecommend | #180 | 병합 | 2026-12-21 | iaynu |
| docs/iaynu/demo-emergency | #181 | 병합 | 2026-12-21 | iaynu |
| docs/iaynu/fix-end-trip-note | #182 | 병합 | 2026-12-21 | iaynu |
| fix/iaynu/named-edit-user-draft | #183 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/pregen-all | #184 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/map-216-pins | #185 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/ui-small-text | #186 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/ui-unify | #190 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/ui-mate-pink | #191 | 닫힘 | 2026-12-21 | iaynu |
| feat/iaynu/ui-flow | #192 | 닫힘 | 2026-12-21 | iaynu |
| feat/iaynu/ui-voice-plan | #194 | 닫힘 | 2026-12-21 | iaynu |
| feat/iaynu/ui-drive-exit | #197 | 닫힘 | 2026-12-21 | iaynu |
| fix/iaynu/ui-flicker | #200 | 병합 | 2026-12-21 | iaynu |
| fix/iaynu/plan-ask | #201 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/stt-compare | #202 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/saved-name | #203 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/integrate-travel-demo | #204 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/script-ride-docs | #205 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/pregen-ride-times | #206 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/tts-cache-384 | #207 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/screen-voice | #208 | 병합 | 2026-12-21 | iaynu |
| fix/iaynu/scripts-envfile | #209 | 병합 | 2026-12-21 | iaynu |
| feat/iaynu/screen-voice-mp3 | #210 | 병합 | 2026-12-21 | iaynu |
| docs/iaynu/uiux-voice-changelog | #211 | 병합 | 2026-12-21 | iaynu |
| ui/iaynu/overlap | #212 | 병합 | 2026-12-21 | iaynu |
| ux/iaynu/return-time | #213 | 병합 | 2026-12-21 | iaynu |
| fix/iaynu/voice-nlu-4 | #214 | 병합 | 2026-12-21 | iaynu |
| ux/iaynu/course-map | #215 | 병합 | 2026-12-21 | iaynu |
| ux/iaynu/course-say | #216 | 병합 | 2026-12-21 | iaynu |
| fix/iaynu/approve-this-way | #217 | 병합 | 2026-12-21 | iaynu |
| ui/iaynu/disabled-ui | #219 | 병합 | 2026-12-21 | iaynu |
| voice/iaynu/arrival-voice | #220 | 병합 | 2026-12-21 | iaynu |
| docs/iaynu/uiux-changelog-update | #221 | 병합 | 2026-12-21 | iaynu |
| fix/iaynu/map-8765 | #222 | 병합 | 2026-12-21 | iaynu |
| docs/iaynu/uiux-changelog-2 | #223 | 병합 | 2026-12-21 | iaynu |
| docs/iaynu/del-old-docs | #225 | 병합 | 2026-12-21 | iaynu |
| voice/iaynu/screen-53 | #226 | 병합 | 2026-12-22 | iaynu |
| ui/iaynu/yj3 | #227 | 병합 | 2026-12-22 | iaynu |
| ui/iaynu/yj3-fix2 | #228 | 닫힘 | 2026-12-22 | iaynu |
| ui/iaynu/yj3-fix3 | #229 | 병합 | 2026-12-22 | iaynu |
| fix/iaynu/web-proxy | #230 | 병합 | 2026-12-22 | iaynu |
| fix/iaynu/road-fallback | #231 | 병합 | 2026-12-22 | iaynu |
| ui/iaynu/map-white | #232 | 병합 | 2026-12-22 | iaynu |
| fix/iaynu/split-two-values | #262 | 병합 | 2026-12-22 | iaynu |

### 1-2. 보존 (열린 PR 5개)

| 브랜치 | PR | 상태 | 마지막 커밋 | 작성자 |
|---|---|---|---|---|
| feat/doosh2311/nlu-claude-only | #82 | 열림 | 2026-12-15 | doosh2311 (팀) |
| feat/iaynu/advise-outside | #146 | 열림 | 2026-12-20 | iaynu |
| feat/iaynu/region-first-question | #187 | 열림 | 2026-12-21 | iaynu |
| feat/iaynu/region-theme-title | #188 | 열림 | 2026-12-21 | iaynu |
| feat/ask-status-itinerary | #264 | 열림 | 2027-01-01 | iaynu |

열린 PR 5개 중 #264(feat/ask-status-itinerary)는 기존 안내(#82 #146 #187 #188 #262)에 없던 새 PR입니다. #262는 이미 병합되어 원격 브랜치가 없습니다.

### 1-3. 판단 필요 (PR 없음 7개)

| 브랜치 | main에 없는 커밋 | 마지막 커밋 | 작성자 | 최근 커밋 3개(요약) |
|---|---|---|---|---|
| docs/danizuriyurimii/draft | 1 | 2026-11-30 | danizuriyurimii | docs: 자기소개 문서 추가 / Merge pull request #1 from iaynu/docs/iaynu/hello / docs: 팀원 소개 파일 추가 |
| docs/dmsji746-ctrl/hello | 1 | 2026-11-30 | 이은지 | docs: 자기소개 연습 파일 추가 / Merge pull request #1 from iaynu/docs/iaynu/hello / docs: 팀원 소개 파일 추가 |
| docs/seoseongmin1/hello | 1 | 2026-11-30 | seoseongmin1 | docs: 팀원 소개 파일 추가 / chore: 팀 초기 세팅 / Initial commit |
| feat/doosh2311/mvp-demo | 34 | 2026-12-14 | doosh2311 | fix(android): 시연 때 디버그 줄 숨기기, 뒤로 가기에 여행 유지 / merge: 짧은 추천 요청 규칙을 시연 브랜치에 합치기 / feat(nlu): 짧은 추천 요청을 LLM 없이 규칙으로 처리 |
| feat/doosh2311/mvp-merge | 38 | 2026-12-14 | doosh2311 | merge: 새 main(f134da2)의 질문 상태·시각 해석·LLM 안전장치와 합치기 / Merge the demo app shell fix into the merged branch / Merge pull request #41 from iaynu/feat/iaynu/time-core |
| gilmok | 1 | 2026-12-15 | seoseongmin1 | Import gilmok from seoseongmin1/gilmok / docs(contract): 1.5.2 음성 응답·서버 STT 설명 보강 (문장만) (#76) / fix(nlu): 목적지 준비 질문에서 거절 끝말이 붙은 말을 목적지로 저장하지 않는다 (#75) |
| module/m4 | 0 | 2026-11-30 | seoseongmin1 | Merge pull request #1 from iaynu/docs/iaynu/hello / docs: 팀원 소개 파일 추가 / chore: 팀 초기 세팅 |

`module/m4`는 main에 없는 커밋이 0개라 내용상 이미 main에 포함됩니다. 다만 팀원 브랜치이므로 팀원 확인 후 정리합니다. `feat/doosh2311/mvp-demo`·`mvp-merge`는 main에 없는 커밋이 30개 넘게 있어 삭제하면 작업이 사라집니다.

### 1-4. 팀 확인 목록 (12개, 삭제 후보 아님)

| 브랜치 | PR | 상태 | 마지막 커밋 | 작성자 |
|---|---|---|---|---|
| docs/danizuriyurimii/draft | - | PR없음 | 2026-11-30 | danizuriyurimii |
| docs/dmsji746-ctrl/hello | - | PR없음 | 2026-11-30 | 이은지 |
| docs/seoseongmin1/hello | - | PR없음 | 2026-11-30 | seoseongmin1 |
| feat/doosh2311/mvp-demo | - | PR없음 | 2026-12-14 | doosh2311 |
| feat/doosh2311/mvp-merge | - | PR없음 | 2026-12-14 | doosh2311 |
| gilmok | - | PR없음 | 2026-12-15 | seoseongmin1 |
| module/m4 | - | PR없음 | 2026-11-30 | seoseongmin1 |
| fix/doosh2311/engine-contract-151 | #57 | 병합 | 2026-12-15 | doosh2311 |
| feat/doosh2311/nlu-claude-only | #82 | 열림 | 2026-12-15 | doosh2311 |
| feat/doosh2311/demo-connect | #83 | 병합 | 2026-12-15 | doosh2311 |
| codex/travel-mate-demo | #218 | 병합 | 2026-12-21 | doosh2311 |
| fix/seongmin/travel-demo-recovery | #224 | 병합 | 2026-12-22 | doosh2311 |

## 2. 로컬 worktree

전체 198개 = 사용 중 7 + 주의 21 + 삭제 안전 157 + PR 없음·변경 없음 13. 경로 표기: `W/`=C:/Users/user/orca/workspaces/lg-thinq-mate/, `T/`=C:/Users/user/AppData/Local/Temp/.

판정 기준: 사용 중 = 메인 체크아웃, 열린 PR 브랜치, 이 문서용 worktree, 7일 안에 HEAD가 바뀐 곳. `orca worktree ps --since 7d`에는 폴더형 봇 4곳만 나오고 저장소 worktree에 붙은 에이전트는 없었습니다. 그래서 HEAD/reflog 수정 시각으로 판단했습니다(나머지는 모두 약 10일 이상 전).

### 2-1. 사용 중 (7개)

| 경로 | 브랜치 | PR | 미커밋 | 미푸시 | 사유 |
|---|---|---|---|---|---|
| (메인) | main | - | 1 | 0 | 메인 체크아웃 |
| T/opus-rq2 | feat/iaynu/region-theme-title | #188 | 0 | 0 | 열린 PR |
| T/wt264 | pr264 | - | 0 | 2 | 최근 1시간 이내 변경 |
| W/branchdoc | docs/branch-cleanup-candidates | - | 0 | 0 | 이 문서 작업용 |
| W/rules-misses | feat/iaynu/region-first-question | #187 | 0 | 0 | 열린 PR |
| W/status-eta | feat/ask-status-itinerary | #264 | 0 | 0 | 열린 PR |
| W/tts-eol | voice/tts-eol-gap | - | 1 | 0 | 최근 0.3시간 전 변경 |

### 2-2. 주의 (21개, 미커밋 또는 미푸시 있음)

미푸시 = 원격에 없는 커밋 수(원격 브랜치 없으면 origin/main 기준). `C:/Temp/pm-prNNN`은 PR 검토용 임시 worktree로 보이며, 해당 PR이 병합되었어도 로컬 커밋이 원격에 없어서 주의로 분류했습니다.

| 경로 | 브랜치 | PR | 미커밋 | 미푸시 | 메모 |
|---|---|---|---|---|---|
| C:/Temp/pm-pr162 | pm162 | - | 0 | 3 | PR #162 병합, 원격 브랜치 없음 |
| C:/Temp/pm-pr164 | pm164 | - | 0 | 1 | PR #164 병합, 원격 브랜치 없음 |
| C:/Temp/pm-pr165 | pm165 | - | 0 | 2 | PR #165 병합, 원격 브랜치 없음 |
| C:/Temp/pm-pr166 | pm166 | - | 0 | 2 | PR #166 병합, 원격 브랜치 없음 |
| C:/Temp/pm-pr167 | pm167 | - | 0 | 2 | PR #167 병합, 원격 브랜치 없음 |
| C:/Temp/pm-pr169 | pm169 | - | 0 | 3 | PR #169 병합, 원격 브랜치 없음 |
| C:/Temp/pm-pr170 | pm170 | - | 0 | 2 | PR #170 병합, 원격 브랜치 없음 |
| C:/Temp/pm-pr172 | pm172 | - | 0 | 2 | PR #172 병합, 원격 브랜치 없음 |
| C:/Temp/pm-pr174 | pm174 | - | 0 | 2 | PR #174 병합, 원격 브랜치 없음 |
| C:/Temp/pm-pr175 | pm175 | - | 0 | 2 | PR #175 병합, 원격 브랜치 없음 |
| C:/Temp/pm-pr178 | pm178 | - | 0 | 3 | PR #178 병합, 원격 브랜치 없음 |
| C:/Temp/pm-pr206 | (detached) | - | 0 | 2 | PR #206 병합 |
| T/opus-rq3 | feat/iaynu/station-start | - | 0 | 1 | 원격 브랜치 없음 |
| W/anchovy | feat/iaynu/saved-toggle | - | 3 | 0 | 원격 브랜치 없음 |
| W/contract-1-5-2 | feat/iaynu/contract-1-5-2 | #58 | 1 | 0 |  |
| W/contract-1-6 | (detached) | - | 0 | 1 |  |
| W/feat-iaynu-tts-ops | iaynu/feat/iaynu/tts-ops | - | 0 | 3 | 원격 브랜치 없음 |
| W/holdout-v2 | feat/iaynu/holdout-v2 | - | 0 | 1 | 원격 브랜치 없음 |
| W/pr82-merge-main | feat/iaynu/pr82-merge-main | - | 38 | 4 | 원격 브랜치 없음, 삭제·변경 파일 다수, 내용 확인 필수 |
| W/sandperch | iaynu/sandperch | - | 238 | 0 | 원격 브랜치 없음, 삭제·변경 파일 다수, 내용 확인 필수 |
| W/tts-bench | feat/iaynu/tts-bench | - | 0 | 1 | 원격 브랜치 없음 |

### 2-3. 삭제 안전 (157개: PR 병합/닫힘, 미커밋 0, 미푸시 0)

경로는 모두 `W/`(또는 `T/`) 아래, 표기는 `폴더 = 브랜치(PR)`.

<details><summary>목록 펼치기</summary>

- T/opus-gate = fix/iaynu/approve-this-way (#217 병합)
- T/opus-nlu = fix/iaynu/voice-nlu-4 (#214 병합)
- T/opus-ride = feat/iaynu/screen-voice-mp3 (#210 병합)
- W/android-fix = fix/iaynu/android-url-override (#8 병합)
- W/android-shell = feat/iaynu/android-shell (#6 병합)
- W/android-stt = feat/iaynu/android-stt (#62 병합)
- W/announce-tts = fix/iaynu/announce-tts (#162 병합)
- W/arrival-voice = voice/iaynu/arrival-voice (#220 병합)
- W/changelog-2 = docs/iaynu/uiux-changelog-2 (#223 병합)
- W/changelog-update = docs/iaynu/uiux-changelog-update (#221 병합)
- W/contract-1-4 = feat/iaynu/contract-1-4 (#23 병합)
- W/contract-1-5 = feat/iaynu/contract-1-5 (#49 병합)
- W/contract-1-5-1 = feat/iaynu/contract-1-5-1 (#55 병합)
- W/contract-cleanup = feat/iaynu/contract-cleanup (#5 병합)
- W/contract-text = docs/iaynu/contract-speech-text (#76 병합)
- W/contract-v13 = feat/iaynu/contract-v1.3 (#7 병합)
- W/course-map = ux/iaynu/course-map (#215 병합)
- W/course-say = ux/iaynu/course-say (#216 병합)
- W/demo-day = docs/iaynu/demo-day (#163 병합)
- W/demo-emergency = docs/iaynu/demo-emergency (#181 병합)
- W/demo-scenario-test = feat/iaynu/demo-scenario-test (#69 병합)
- W/demo-scripts = feat/iaynu/demo-scripts (#156 병합)
- W/demo-stabilize = feat/iaynu/demo-stabilize (#121 병합)
- W/depart-09 = feat/iaynu/depart-09 (#87 병합)
- W/deploy-aws = docs/iaynu/deploy-aws (#168 병합)
- W/deploy-config = feat/iaynu/deploy-config (#10 병합)
- W/dest-negation = feat/iaynu/dest-negation (#75 병합)
- W/disabled-ui = ui/iaynu/disabled-ui (#219 병합)
- W/docs-del4 = docs/iaynu/del-old-docs (#225 병합)
- W/docs-sync-1215 = docs/iaynu/docs-sync-1215 (#80 병합)
- W/end-trip-rule = fix/iaynu/end-trip-rule (#172 병합)
- W/engine-guard = feat/iaynu/engine-guard (#20 병합)
- W/eval-error-triage = fix/iaynu/eval-error-triage (#79 병합)
- W/eval-followup-end-trip = fix/iaynu/eval-followup-end-trip (#84 병합)
- W/eval-timeout = fix/iaynu/eval-timeout (#78 병합)
- W/eval-v2 = feat/iaynu/eval-v2 (#88 병합)
- W/fix-end-trip = docs/iaynu/fix-end-trip-note (#182 병합)
- W/fix-home-button = fix/iaynu/home-button (#109 병합)
- W/followup-10-11 = fix/iaynu/deploy-m2-followup (#12 병합)
- W/golden-set = test/iaynu/golden-set (#31 병합)
- W/golden-tests-fix = fix/iaynu/golden-tests (#36 병합)
- W/golden-v1-context = test/iaynu/golden-choices (#53 병합)
- W/gurnard = feat/iaynu/themes (#93 병합)
- W/holdout-danger-pipeline = test/iaynu/holdout-danger-pipeline (#108 병합)
- W/integration = feat/iaynu/day1-integration (#4 병합)
- W/llm-400 = fix/iaynu/llm-probe (#51 병합)
- W/llm-core = feat/iaynu/llm-core (#45 병합)
- W/llm-core-2 = feat/iaynu/llm-core-2 (#48 병합)
- W/llm-docs-1216 = docs/iaynu/llm-docs-1216 (#90 병합)
- W/llm-eval = test/iaynu/llm-eval (#50 병합)
- W/llm-keepalive = feat/iaynu/llm-keepalive (#81 병합)
- W/llm-plain-json = feat/iaynu/llm-plain-json (#54 병합)
- W/llm-prep = feat/iaynu/llm-prep (#34 병합)
- W/llm-prompt-cleanup = feat/iaynu/llm-prompt-cleanup (#73 병합)
- W/llm-safeguards = feat/iaynu/llm-safeguards (#35 병합)
- W/llm-schema = feat/iaynu/llm-schema33 (#52 병합)
- W/llm-stability = feat/iaynu/llm-stability (#164 병합)
- W/llm-time-rules = feat/iaynu/llm-time-rules-2 (#42 병합)
- W/llm-timeout-probe = fix/iaynu/llm-timeout-probe (#85 병합)
- W/llm-unified-bat = feat/iaynu/llm-unified-bat (#167 병합)
- W/m2-rules = feat/iaynu/m2-rules (#11 병합)
- W/map-8765 = fix/iaynu/map-8765 (#222 병합)
- W/map-pins = feat/iaynu/map-216-pins (#185 병합)
- W/merge-c = feat/iaynu/merge-dev-c (#56 병합)
- W/milestones-doc = docs/iaynu/milestones-update (#159 병합)
- W/minute-delta = fix/iaynu/minute-delta (#122 병합)
- W/morning = docs/iaynu/morning (#171 병합)
- W/nlu-flex1 = feat/iaynu/nlu-flex1 (#142 병합)
- W/nlu-likely-confirm = feat/iaynu/nlu-likely-confirm (#147 닫힘)
- W/nlu-stt-assist = feat/iaynu/nlu-stt-assist (#169 병합)
- W/overlap = ui/iaynu/overlap (#212 병합)
- W/pipeline-3a = feat/iaynu/pipeline-3a (#15 병합)
- W/pipeline-3b1 = feat/iaynu/pipeline-3b1 (#16 병합)
- W/pipeline-3b2 = feat/iaynu/pipeline-3b2 (#17 병합)
- W/pipeline-3b3 = feat/iaynu/pipeline-3b3 (#18 병합)
- W/pipeline-3b4 = feat/iaynu/pipeline-3b4 (#25 병합)
- W/pipeline-approve = feat/iaynu/pipeline-approve (#14 병합)
- W/pipeline-core = feat/iaynu/pipeline-core (#9 병합)
- W/places-16 = feat/iaynu/place-aliases (#101 병합)
- W/places-16-data = feat/iaynu/places-photos (#103 병합)
- W/places216 = feat/iaynu/places216 (#139 병합)
- W/places216-all = feat/iaynu/places216-all (#157 병합)
- W/places216-docs = docs/iaynu/places216-notes (#140 병합)
- W/places216-photos = feat/iaynu/places216-photos (#141 병합)
- W/places216-region-first = feat/iaynu/places216-region-first (#151 병합)
- W/places216-scene = feat/iaynu/places216-scene (#158 병합)
- W/places216-search = feat/iaynu/places216-search (#152 병합)
- W/places216-usable = feat/iaynu/places216-usable (#150 병합)
- W/places64 = feat/iaynu/places64 (#136 병합)
- W/plan-ask = fix/iaynu/plan-ask (#201 병합)
- W/pm-tasks = docs/iaynu/milestone-m32 (#124 병합)
- W/post-3b3-cleanup = feat/iaynu/post-3b3-cleanup (#21 병합)
- W/pregen-all = feat/iaynu/pregen-all (#184 병합)
- W/prep-answers = fix/iaynu/prep-answers (#166 병합)
- W/prep-flow = feat/iaynu/prep-flow (#91 병합)
- W/prep-voice = feat/iaynu/prep-voice (#72 병합)
- W/presentation-polish = fix/iaynu/presentation-polish (#126 병합)
- W/qa-recheck = fix/iaynu/qa-recheck (#161 병합)
- W/question-touch-expiry = fix/iaynu/question-touch-expiry (#128 병합)
- W/region-fixture = feat/iaynu/region-fixture (#89 병합)
- W/reject-parity = feat/iaynu/reject-parity (#129 병합)
- W/return-time = ux/iaynu/return-time (#213 병합)
- W/rules-audit = feat/iaynu/rules-audit (#74 병합)
- W/rules-coverage = feat/iaynu/rules-coverage (#170 병합)
- W/rules-coverage-fix = docs/iaynu/rules-coverage-fix (#179 병합)
- W/rules-misses-prep = fix/iaynu/rules-misses-prep (#176 닫힘)
- W/rules-more = feat/iaynu/rules-more (#67 병합)
- W/s1s2-sheet = docs/iaynu/s1s2-procedure (#32 병합)
- W/saved-name = feat/iaynu/saved-name (#203 병합)
- W/schema-v1-1 = feat/iaynu/schema-v1-1 (#3 병합)
- W/script-align = feat/iaynu/script-align (#104 병합)
- W/search-region = feat/iaynu/search-region (#154 병합)
- W/server-3-ask-questions = feat/iaynu/server-3-ask-questions (#68 병합)
- W/server-3-destination-voice = feat/iaynu/server-3-destination-voice (#66 병합)
- W/server-5-modes = feat/iaynu/server-5-modes (#64 병합)
- W/server-6-ui-actions = feat/iaynu/server-6-ui-actions (#65 병합)
- W/server-7-revise = feat/iaynu/server-7-revise (#60 병합)
- W/server-7b-revise = feat/iaynu/server-7b-revise (#70 닫힘)
- W/server-8-drive = feat/iaynu/server-8-drive (#61 병합)
- W/server-answers = feat/iaynu/server-answers (#30 병합)
- W/server-questions = feat/iaynu/server-questions (#29 병합)
- W/server-session-mode = feat/iaynu/server-session-mode (#26 병합)
- W/sim-freeze = feat/iaynu/sim-freeze (#106 병합)
- W/slack-min = feat/iaynu/slack-min (#131 병합)
- W/spec-profile-clock = feat/iaynu/spec-profile-clock (#114 병합)
- W/spec-server-2 = feat/iaynu/spec-server-2 (#116 병합)
- W/spec-server-2-followup = fix/iaynu/spec-server-2-followup (#119 병합)
- W/speech-doc = docs/iaynu/speech-responses-text (#77 병합)
- W/start-phrase = docs/iaynu/start-phrase (#173 병합)
- W/state-snapshot = feat/iaynu/state-snapshot (#144 병합)
- W/stt-compare = feat/iaynu/stt-compare (#202 병합)
- W/stt-server = feat/iaynu/stt-server (#63 병합)
- W/test-stabilize = fix/iaynu/test-stabilize (#127 병합)
- W/time-answers = feat/iaynu/time-answers (#44 병합)
- W/time-core = feat/iaynu/time-core (#41 병합)
- W/trip-summary-fields = feat/iaynu/trip-summary-fields (#132 병합)
- W/tts-announce-wait = fix/iaynu/tts-announce-wait (#100 병합)
- W/tts-openai = feat/iaynu/tts-openai (#86 병합)
- W/tts-script-texts = feat/iaynu/tts-script-texts (#102 병합)
- W/tts-sentence = feat/iaynu/tts-stage4 (#97 병합)
- W/tts-server = feat/iaynu/tts-server (#71 병합)
- W/tts-test-kit = feat/iaynu/tts-test-kit (#59 닫힘)
- W/ui-connect = feat/iaynu/ui-connect (#94 병합)
- W/ui-demo-polish = fix/iaynu/ui-demo-polish (#105 병합)
- W/ui-flicker = fix/iaynu/ui-flicker (#200 병합)
- W/ui-flow = feat/iaynu/ui-drive-exit (#197 닫힘)
- W/ui-scene08 = feat/iaynu/ui-scene08 (#107 병합)
- W/ui-small = feat/iaynu/ui-small-text (#186 병합)
- W/uiux-changelog = docs/iaynu/uiux-voice-changelog (#211 병합)
- W/unify-spec-216 = feat/iaynu/unify-spec-216 (#160 병합)
- W/via-negative-detour = fix/iaynu/via-negative-detour (#143 병합)
- W/voice53 = voice/iaynu/screen-53 (#226 병합)
- W/web-place-search = feat/iaynu/web-place-search (#149 병합)
- W/web-polish = feat/iaynu/web-polish (#155 병합)
- W/web-qa-feedback = feat/iaynu/web-qa-feedback (#145 병합)
- W/web-qa-feedback2 = feat/iaynu/web-qa-feedback2 (#148 병합)
- W/web-search-server = feat/iaynu/web-search-server (#153 병합)

</details>

### 2-4. PR 없음 · 변경 없음 (13개, 판단 필요)

PR이 없고 미커밋·미푸시도 없는(origin/main에 모두 포함) worktree입니다. 내용 손실 위험은 낮지만 기준(PR 상태)으로 확정할 수 없어 별도 분류했습니다.

| 경로 | 브랜치 |
|---|---|
| C:/Temp/pm-pr151 | (detached) |
| C:/Temp/pm-pr152 | pm-pr152 |
| C:/Temp/pm-pr153 | pm-pr153 |
| C:/Temp/pm-pr154b | pm-pr154b |
| C:/Temp/pm-pr155 | pm-pr155 |
| C:/Temp/pm-pr155c | pm-pr155c |
| W/approval-gate | feat/iaynu/approval-gate |
| W/core-server | feat/iaynu/core-server |
| W/run-server | run/iaynu/local-server |
| W/scene03 | fix/iaynu/scene03-no-reaction |
| W/seabass | iaynu/seabass |
| W/stubs | feat/iaynu/module-stubs |
| W/voice-bridge | feat/iaynu/voice-bridge |

## 3. 로컬 브랜치 (worktree 없는 111개)

삭제 안전 36 / 주의 3 / PR 없음 68 / 팀원 커밋 4.

### 3-1. 삭제 안전 (36개, PR 병합/닫힘이고 원격 또는 PR 머리 기준 미푸시 0)

`chore/iaynu/dev-a-setup`(#2), `docs/iaynu/pm-tasks`(#46), `feat/iaynu/contract-1-6`(#110), `feat/iaynu/contract-1-6-review`(#112), `feat/iaynu/integrate-travel-demo`(#204), `feat/iaynu/llm-time-rules`(#38), `feat/iaynu/mate-home-hello-ending`(#111), `feat/iaynu/name-pick`(#92), `feat/iaynu/places-16`(#98), `feat/iaynu/places-16-data`(#99), `feat/iaynu/pregen-ride-times`(#206), `feat/iaynu/remove-stop-rerecommend`(#180), `feat/iaynu/screen-voice`(#208), `feat/iaynu/script-ride-docs`(#205), `feat/iaynu/spec-screen-2`(#118), `feat/iaynu/tts-cache-384`(#207), `feat/iaynu/tts-pregen-enumerate`(#165), `feat/iaynu/tts-sentence`(#95), `feat/iaynu/tts-stage3`(#96), `feat/iaynu/ui-flow`(#192), `feat/iaynu/ui-mate-pink`(#191), `feat/iaynu/ui-unify`(#190), `feat/iaynu/ui-voice-plan`(#194), `fix/iaynu/named-edit-user-draft`(#183), `fix/iaynu/road-fallback`(#231), `fix/iaynu/rules-misses`(#175), `fix/iaynu/rules-misses-barge`(#178), `fix/iaynu/rules-misses-edit`(#177), `fix/iaynu/scripts-envfile`(#209), `fix/iaynu/start-phrases`(#174), `fix/iaynu/web-proxy`(#230), `test/iaynu/golden-v1-context`(#37), `ui/iaynu/map-white`(#232), `ui/iaynu/yj3`(#227), `ui/iaynu/yj3-fix2`(#228), `ui/iaynu/yj3-fix3`(#229)

### 3-2. 주의 (3개)

| 브랜치 | PR | 상태 | 미푸시 | 원격 |
|---|---|---|---|---|
| feat/iaynu/advise-outside | #146 | 열림 | 0 | 있음 |
| test/iaynu/golden-hours-fix | #47 | 병합 | 4 | 없음 |
| test/iaynu/golden-v1-timefree | #43 | 병합 | 11 | 없음 |

### 3-3. PR 없음 (68개, 판단 필요)

main 기준 앞선 커밋이 0이면 main에 이미 포함된 브랜치입니다.

- main에 포함됨(앞선 커밋 0) 38개: `docs/iaynu/s1s2-sheet`, `feat/iaynu/llm-eval`, `fix/iaynu/llm-400-probe`, `iaynu/albatross`, `iaynu/anchovy`, `iaynu/bristlemouth`, `iaynu/cusk`, `iaynu/cutlassfish`, `iaynu/gannet`, `iaynu/gurnard`, `iaynu/hydroid`, `iaynu/kelp`, `iaynu/mudskipper`, `iaynu/pleco`, `iaynu/pyrosome`, `iaynu/saithe`, `iaynu/soapfish`, `iaynu/taniwha`, `iaynu/tautog`, `pm-pr154`, `pm-pr156`, `pm-pr157`, `pm-pr158`, `pm-pr161`, `pm204`, `pr141`, `pr141b`, `pr141c`, `pr141d`, `pr142`, `pr143`, `pr144d`, `pr145b`, `pr148`, `pr149`, `pr150`, `pr150b`, `pr151`

- main에 없는 커밋 있음 30개 (삭제 전 확인):

| 브랜치 | main에 없는 커밋 | 원격 | 마지막 커밋 |
|---|---|---|---|
| backup/pr82-merge-main-wip-20261216 | 5 | 없음 | 2026-12-16 |
| docs/iaynu/consent-provider-fix | 1 | 없음 | 2026-12-21 |
| pm-pr160 | 1 | 없음 | 2026-12-21 |
| pm-pr162 | 2 | 없음 | 2026-12-21 |
| pm163 | 3 | 없음 | 2026-12-21 |
| pm168 | 2 | 없음 | 2026-12-21 |
| pm171 | 1 | 없음 | 2026-12-21 |
| pm173 | 1 | 없음 | 2026-12-21 |
| pm188 | 4 | 없음 | 2026-12-21 |
| pm189 | 1 | 없음 | 2026-12-21 |
| pm190 | 2 | 없음 | 2026-12-21 |
| pm191 | 3 | 없음 | 2026-12-21 |
| pm194 | 4 | 없음 | 2026-12-21 |
| pm197 | 5 | 없음 | 2026-12-21 |
| pm200 | 1 | 없음 | 2026-12-21 |
| pm201 | 1 | 없음 | 2026-12-21 |
| pm202 | 1 | 없음 | 2026-12-21 |
| pm203 | 1 | 없음 | 2026-12-21 |
| pm205 | 2 | 없음 | 2026-12-21 |
| pm206 | 1 | 없음 | 2026-12-21 |
| pm207 | 1 | 없음 | 2026-12-21 |
| pm208 | 1 | 없음 | 2026-12-21 |
| pm209 | 1 | 없음 | 2026-12-21 |
| pm210 | 1 | 없음 | 2026-12-21 |
| pr147 | 2 | 없음 | 2026-12-20 |
| pr180 | 1 | 없음 | 2026-12-21 |
| pr183 | 2 | 없음 | 2026-12-21 |
| pr184 | 1 | 없음 | 2026-12-21 |
| pr185 | 1 | 없음 | 2026-12-21 |
| pr186 | 2 | 없음 | 2026-12-21 |

### 3-4. 팀원 커밋 로컬 브랜치 (팀 확인 목록)

- `developA` (seoseongmin1)
- `feat/iaynu/demo-connect-rebased` (doosh2311)
- `pr144` (pm)
- `pr145` (pm)

## 4. 정리용 안전 명령 초안

**실행하지 말 것 — 주인이 확인 후 따로 지시.** 아래는 텍스트 초안이며 어떤 것도 실행되지 않았습니다. 팀원 브랜치와 열린 PR 브랜치는 포함하지 않았습니다.

```bash
# [원격] 1-1 삭제 후보 (병합/닫힘 PR, 본인 브랜치) - 20개씩 묶음
git push origin --delete docs/iaynu/pm-tasks feat/iaynu/contract-1-5 test/iaynu/llm-eval fix/iaynu/llm-probe feat/iaynu/llm-schema33 test/iaynu/golden-choices feat/iaynu/llm-plain-json feat/iaynu/contract-1-5-1 feat/iaynu/merge-dev-c feat/iaynu/contract-1-5-2 feat/iaynu/tts-test-kit feat/iaynu/server-7-revise feat/iaynu/server-8-drive feat/iaynu/android-stt feat/iaynu/stt-server feat/iaynu/server-5-modes feat/iaynu/server-6-ui-actions feat/iaynu/server-3-destination-voice feat/iaynu/rules-more feat/iaynu/server-3-ask-questions
git push origin --delete feat/iaynu/demo-scenario-test feat/iaynu/server-7b-revise feat/iaynu/tts-server feat/iaynu/prep-voice feat/iaynu/llm-prompt-cleanup feat/iaynu/rules-audit feat/iaynu/dest-negation docs/iaynu/contract-speech-text docs/iaynu/speech-responses-text fix/iaynu/eval-timeout fix/iaynu/eval-error-triage docs/iaynu/docs-sync-1215 feat/iaynu/llm-keepalive fix/iaynu/eval-followup-end-trip fix/iaynu/llm-timeout-probe feat/iaynu/tts-openai feat/iaynu/depart-09 feat/iaynu/eval-v2 feat/iaynu/region-fixture docs/iaynu/llm-docs-1216
git push origin --delete feat/iaynu/prep-flow feat/iaynu/name-pick feat/iaynu/themes feat/iaynu/ui-connect feat/iaynu/tts-sentence feat/iaynu/tts-stage3 feat/iaynu/tts-stage4 feat/iaynu/places-16 feat/iaynu/places-16-data fix/iaynu/tts-announce-wait feat/iaynu/place-aliases feat/iaynu/tts-script-texts feat/iaynu/places-photos feat/iaynu/script-align fix/iaynu/ui-demo-polish feat/iaynu/sim-freeze feat/iaynu/ui-scene08 test/iaynu/holdout-danger-pipeline fix/iaynu/home-button feat/iaynu/contract-1-6
git push origin --delete feat/iaynu/mate-home-hello-ending feat/iaynu/contract-1-6-review feat/iaynu/u3-tv-u6-advisory feat/iaynu/mood-photos feat/iaynu/nlu-likely-confirm feat/iaynu/places216-all feat/iaynu/places216-scene docs/iaynu/milestones-update feat/iaynu/unify-spec-216 fix/iaynu/qa-recheck fix/iaynu/announce-tts docs/iaynu/demo-day feat/iaynu/llm-stability feat/iaynu/tts-pregen-enumerate fix/iaynu/prep-answers feat/iaynu/llm-unified-bat docs/iaynu/deploy-aws feat/iaynu/nlu-stt-assist feat/iaynu/rules-coverage docs/iaynu/morning
git push origin --delete fix/iaynu/end-trip-rule docs/iaynu/start-phrase fix/iaynu/start-phrases fix/iaynu/rules-misses fix/iaynu/rules-misses-prep fix/iaynu/rules-misses-edit fix/iaynu/rules-misses-barge docs/iaynu/rules-coverage-fix feat/iaynu/remove-stop-rerecommend docs/iaynu/demo-emergency docs/iaynu/fix-end-trip-note fix/iaynu/named-edit-user-draft feat/iaynu/pregen-all feat/iaynu/map-216-pins feat/iaynu/ui-small-text feat/iaynu/ui-unify feat/iaynu/ui-mate-pink feat/iaynu/ui-flow feat/iaynu/ui-voice-plan feat/iaynu/ui-drive-exit
git push origin --delete fix/iaynu/ui-flicker fix/iaynu/plan-ask feat/iaynu/stt-compare feat/iaynu/saved-name feat/iaynu/integrate-travel-demo feat/iaynu/script-ride-docs feat/iaynu/pregen-ride-times feat/iaynu/tts-cache-384 feat/iaynu/screen-voice fix/iaynu/scripts-envfile feat/iaynu/screen-voice-mp3 docs/iaynu/uiux-voice-changelog ui/iaynu/overlap ux/iaynu/return-time fix/iaynu/voice-nlu-4 ux/iaynu/course-map ux/iaynu/course-say fix/iaynu/approve-this-way ui/iaynu/disabled-ui voice/iaynu/arrival-voice
git push origin --delete docs/iaynu/uiux-changelog-update fix/iaynu/map-8765 docs/iaynu/uiux-changelog-2 docs/iaynu/del-old-docs voice/iaynu/screen-53 ui/iaynu/yj3 ui/iaynu/yj3-fix2 ui/iaynu/yj3-fix3 fix/iaynu/web-proxy fix/iaynu/road-fallback ui/iaynu/map-white fix/iaynu/split-two-values

# [로컬 worktree] 2-3 삭제 안전 (변경 없는 것만 --force 없이 제거)
git worktree remove "C:/Users/user/AppData/Local/Temp/opus-gate"
git worktree remove "C:/Users/user/AppData/Local/Temp/opus-nlu"
git worktree remove "C:/Users/user/AppData/Local/Temp/opus-ride"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/android-fix"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/android-shell"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/android-stt"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/announce-tts"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/arrival-voice"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/changelog-2"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/changelog-update"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/contract-1-4"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/contract-1-5"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/contract-1-5-1"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/contract-cleanup"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/contract-text"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/contract-v13"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/course-map"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/course-say"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/demo-day"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/demo-emergency"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/demo-scenario-test"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/demo-scripts"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/demo-stabilize"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/depart-09"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/deploy-aws"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/deploy-config"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/dest-negation"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/disabled-ui"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/docs-del4"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/docs-sync-1215"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/end-trip-rule"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/engine-guard"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/eval-error-triage"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/eval-followup-end-trip"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/eval-timeout"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/eval-v2"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/fix-end-trip"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/fix-home-button"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/followup-10-11"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/golden-set"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/golden-tests-fix"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/golden-v1-context"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/gurnard"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/holdout-danger-pipeline"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/integration"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-400"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-core"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-core-2"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-docs-1216"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-eval"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-keepalive"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-plain-json"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-prep"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-prompt-cleanup"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-safeguards"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-schema"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-stability"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-time-rules"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-timeout-probe"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/llm-unified-bat"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/m2-rules"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/map-8765"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/map-pins"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/merge-c"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/milestones-doc"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/minute-delta"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/morning"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/nlu-flex1"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/nlu-likely-confirm"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/nlu-stt-assist"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/overlap"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/pipeline-3a"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/pipeline-3b1"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/pipeline-3b2"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/pipeline-3b3"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/pipeline-3b4"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/pipeline-approve"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/pipeline-core"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/places-16"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/places-16-data"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/places216"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/places216-all"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/places216-docs"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/places216-photos"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/places216-region-first"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/places216-scene"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/places216-search"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/places216-usable"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/places64"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/plan-ask"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/pm-tasks"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/post-3b3-cleanup"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/pregen-all"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/prep-answers"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/prep-flow"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/prep-voice"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/presentation-polish"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/qa-recheck"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/question-touch-expiry"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/region-fixture"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/reject-parity"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/return-time"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/rules-audit"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/rules-coverage"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/rules-coverage-fix"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/rules-misses-prep"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/rules-more"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/s1s2-sheet"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/saved-name"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/schema-v1-1"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/script-align"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/search-region"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/server-3-ask-questions"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/server-3-destination-voice"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/server-5-modes"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/server-6-ui-actions"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/server-7-revise"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/server-7b-revise"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/server-8-drive"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/server-answers"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/server-questions"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/server-session-mode"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/sim-freeze"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/slack-min"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/spec-profile-clock"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/spec-server-2"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/spec-server-2-followup"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/speech-doc"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/start-phrase"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/state-snapshot"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/stt-compare"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/stt-server"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/test-stabilize"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/time-answers"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/time-core"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/trip-summary-fields"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/tts-announce-wait"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/tts-openai"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/tts-script-texts"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/tts-sentence"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/tts-server"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/tts-test-kit"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/ui-connect"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/ui-demo-polish"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/ui-flicker"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/ui-flow"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/ui-scene08"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/ui-small"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/uiux-changelog"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/unify-spec-216"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/via-negative-detour"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/voice53"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/web-place-search"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/web-polish"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/web-qa-feedback"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/web-qa-feedback2"
git worktree remove "C:/Users/user/orca/workspaces/lg-thinq-mate/web-search-server"

# [로컬 브랜치] worktree 제거 뒤, PR이 병합/닫힘인 브랜치 (squash 병합이라 -D 필요할 수 있음)
git branch -D fix/iaynu/approve-this-way fix/iaynu/voice-nlu-4 feat/iaynu/screen-voice-mp3 fix/iaynu/android-url-override feat/iaynu/android-shell feat/iaynu/android-stt fix/iaynu/announce-tts voice/iaynu/arrival-voice docs/iaynu/uiux-changelog-2 docs/iaynu/uiux-changelog-update feat/iaynu/contract-1-4 feat/iaynu/contract-1-5 feat/iaynu/contract-1-5-1 feat/iaynu/contract-cleanup docs/iaynu/contract-speech-text
git branch -D feat/iaynu/contract-v1.3 ux/iaynu/course-map ux/iaynu/course-say docs/iaynu/demo-day docs/iaynu/demo-emergency feat/iaynu/demo-scenario-test feat/iaynu/demo-scripts feat/iaynu/demo-stabilize feat/iaynu/depart-09 docs/iaynu/deploy-aws feat/iaynu/deploy-config feat/iaynu/dest-negation ui/iaynu/disabled-ui docs/iaynu/del-old-docs docs/iaynu/docs-sync-1215
git branch -D fix/iaynu/end-trip-rule feat/iaynu/engine-guard fix/iaynu/eval-error-triage fix/iaynu/eval-followup-end-trip fix/iaynu/eval-timeout feat/iaynu/eval-v2 docs/iaynu/fix-end-trip-note fix/iaynu/home-button fix/iaynu/deploy-m2-followup test/iaynu/golden-set fix/iaynu/golden-tests test/iaynu/golden-choices feat/iaynu/themes test/iaynu/holdout-danger-pipeline feat/iaynu/day1-integration
git branch -D fix/iaynu/llm-probe feat/iaynu/llm-core feat/iaynu/llm-core-2 docs/iaynu/llm-docs-1216 test/iaynu/llm-eval feat/iaynu/llm-keepalive feat/iaynu/llm-plain-json feat/iaynu/llm-prep feat/iaynu/llm-prompt-cleanup feat/iaynu/llm-safeguards feat/iaynu/llm-schema33 feat/iaynu/llm-stability feat/iaynu/llm-time-rules-2 fix/iaynu/llm-timeout-probe feat/iaynu/llm-unified-bat
git branch -D feat/iaynu/m2-rules fix/iaynu/map-8765 feat/iaynu/map-216-pins feat/iaynu/merge-dev-c docs/iaynu/milestones-update fix/iaynu/minute-delta docs/iaynu/morning feat/iaynu/nlu-flex1 feat/iaynu/nlu-likely-confirm feat/iaynu/nlu-stt-assist ui/iaynu/overlap feat/iaynu/pipeline-3a feat/iaynu/pipeline-3b1 feat/iaynu/pipeline-3b2 feat/iaynu/pipeline-3b3
git branch -D feat/iaynu/pipeline-3b4 feat/iaynu/pipeline-approve feat/iaynu/pipeline-core feat/iaynu/place-aliases feat/iaynu/places-photos feat/iaynu/places216 feat/iaynu/places216-all docs/iaynu/places216-notes feat/iaynu/places216-photos feat/iaynu/places216-region-first feat/iaynu/places216-scene feat/iaynu/places216-search feat/iaynu/places216-usable feat/iaynu/places64 fix/iaynu/plan-ask
git branch -D docs/iaynu/milestone-m32 feat/iaynu/post-3b3-cleanup feat/iaynu/pregen-all fix/iaynu/prep-answers feat/iaynu/prep-flow feat/iaynu/prep-voice fix/iaynu/presentation-polish fix/iaynu/qa-recheck fix/iaynu/question-touch-expiry feat/iaynu/region-fixture feat/iaynu/reject-parity ux/iaynu/return-time feat/iaynu/rules-audit feat/iaynu/rules-coverage docs/iaynu/rules-coverage-fix
git branch -D fix/iaynu/rules-misses-prep feat/iaynu/rules-more docs/iaynu/s1s2-procedure feat/iaynu/saved-name feat/iaynu/schema-v1-1 feat/iaynu/script-align feat/iaynu/search-region feat/iaynu/server-3-ask-questions feat/iaynu/server-3-destination-voice feat/iaynu/server-5-modes feat/iaynu/server-6-ui-actions feat/iaynu/server-7-revise feat/iaynu/server-7b-revise feat/iaynu/server-8-drive feat/iaynu/server-answers
git branch -D feat/iaynu/server-questions feat/iaynu/server-session-mode feat/iaynu/sim-freeze feat/iaynu/slack-min feat/iaynu/spec-profile-clock feat/iaynu/spec-server-2 fix/iaynu/spec-server-2-followup docs/iaynu/speech-responses-text docs/iaynu/start-phrase feat/iaynu/state-snapshot feat/iaynu/stt-compare feat/iaynu/stt-server fix/iaynu/test-stabilize feat/iaynu/time-answers feat/iaynu/time-core
git branch -D feat/iaynu/trip-summary-fields fix/iaynu/tts-announce-wait feat/iaynu/tts-openai feat/iaynu/tts-script-texts feat/iaynu/tts-stage4 feat/iaynu/tts-server feat/iaynu/tts-test-kit feat/iaynu/ui-connect fix/iaynu/ui-demo-polish fix/iaynu/ui-flicker feat/iaynu/ui-drive-exit feat/iaynu/ui-scene08 feat/iaynu/ui-small-text docs/iaynu/uiux-voice-changelog feat/iaynu/unify-spec-216
git branch -D fix/iaynu/via-negative-detour voice/iaynu/screen-53 feat/iaynu/web-place-search feat/iaynu/web-polish feat/iaynu/web-qa-feedback feat/iaynu/web-qa-feedback2 feat/iaynu/web-search-server chore/iaynu/dev-a-setup docs/iaynu/pm-tasks feat/iaynu/contract-1-6 feat/iaynu/contract-1-6-review feat/iaynu/integrate-travel-demo feat/iaynu/llm-time-rules feat/iaynu/mate-home-hello-ending feat/iaynu/name-pick
git branch -D feat/iaynu/places-16 feat/iaynu/places-16-data feat/iaynu/pregen-ride-times feat/iaynu/remove-stop-rerecommend feat/iaynu/screen-voice feat/iaynu/script-ride-docs feat/iaynu/spec-screen-2 feat/iaynu/tts-cache-384 feat/iaynu/tts-pregen-enumerate feat/iaynu/tts-sentence feat/iaynu/tts-stage3 feat/iaynu/ui-flow feat/iaynu/ui-mate-pink feat/iaynu/ui-unify feat/iaynu/ui-voice-plan
git branch -D fix/iaynu/named-edit-user-draft fix/iaynu/road-fallback fix/iaynu/rules-misses fix/iaynu/rules-misses-barge fix/iaynu/rules-misses-edit fix/iaynu/scripts-envfile fix/iaynu/start-phrases fix/iaynu/web-proxy test/iaynu/golden-v1-context ui/iaynu/map-white ui/iaynu/yj3 ui/iaynu/yj3-fix2 ui/iaynu/yj3-fix3

# 정리 후
git worktree prune
git fetch --prune origin
```

`git branch -d`는 squash 병합 브랜치를 "병합 안 됨"으로 거부하므로 위 초안은 PR 상태를 근거로 `-D`를 썼습니다. 실행 전 2-2 주의 목록과 2-4/3-3 판단 필요 목록은 반드시 따로 확인하세요.
