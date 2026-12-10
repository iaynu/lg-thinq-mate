# 개발 A 인수인계 (2026-12-10 기준)

## 지금 상태

- 브랜치: `chore/iaynu/dev-a-setup` (로컬 커밋만, push·PR 전)
- `docs/iaynu/dev-a-rules.md`: A 파트 전용 규칙. 자동 적용되지 않으므로 A의 봇 설명란에 "작업 전에 이 파일을 읽고 따른다"를 넣는다
- `server/schemas.py`: 계약 v1 초안. Fable 검토의 필-1·3·4·7·8·9 반영 완료, 필-6 중 `ItineraryApprove.input_mode`만 추가
- `docs/iaynu/day1-prompts.md`: 1일차 지시문 ①~⑥ (①은 완료)
- `docs/iaynu/schema-v1-review.md`: Fable 검토 결과
- Orca 봇 5개(Fable·Opus·Sonnet·Haiku 등)는 `lg-thinq-mate` 프로젝트에 연결함

## 남은 일 (순서대로)

1. 이 브랜치를 push → PR → 팀원 1명 승인 → merge (팀원이 스키마를 쓰려면 필요)
2. 0일차 회의: 검토 문서의 B·C·UI 질문 확인, 승인 게이트에 `condition_version` 확인이 추가된 것(개정안 4-5와 다름) 공유
3. 1일차 지시문 ②(서버 뼈대·stub) ③(브리지 계약) ⑤(골든셋·공지)를 워크트리를 나눠 병렬 실행 → ②를 머지한 뒤 ④(턴 취소·승인 게이트) → ⑥ 검토
4. 팀 답을 받은 뒤 필-2·5·6, TBD 4건, 권장 11건 반영
5. 팀 공유 후 S1(끼어들기)·S2(호출어) 실기기 실험

## 주의

- 워크트리는 이 브랜치(또는 merge된 main)에서 만든다. 그 전의 main에는 A 파일이 없다.
- 브랜치 이름은 `<타입>/iaynu/<기능>` (예: `feat/iaynu/core-server`, `feat/iaynu/voice-bridge`)
- 커밋·push 전에는 사용자에게 확인받는다 (`AGENTS.md`)
- 저장소 `README.md`는 이전 기획(가족 할 일 배정) 설명이라 갱신이 필요하다. 팀 확인 필요
- 원격에 `module/m4` 브랜치가 있다. M4 계약은 그 작업자와 맞춘다
- 홈 폴더의 `travel-mode-a/`는 옛 사본이다. 수정하지 않는다
