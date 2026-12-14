[1일차 공지 초안] 개발 A (발송 전 검토용)
1. 계약이 1.4.0-draft로 올랐습니다. 새 화면은 옛 서버에서 422·404가 나므로 서버를 먼저 배포해 주세요.
2. 자동 생성물은 contracts/(openapi.json, types.ts, events.ts, bridge.d.ts, fake-bridge.js, BRIDGE.md)에서 받아 쓰고, 손으로 고치지 않습니다. 생성 명령은 docs/iaynu/dev-a-rules.md '명령어' 절.
3. 시험할 때 STUB_MODE=1이면 음성 승인이 동작하지 않습니다. STUB_MODE를 비우거나 m3,m4,m5,m7로 두세요.
4. 스키마 변경은 PR로 올리고 개발 A 승인을 받습니다. 경계를 넘는 변경은 CONTRACT_VERSION을 올립니다.
5. 팀 질문 목록: https://github.com/iaynu/lg-thinq-mate/blob/main/docs/iaynu/team-questions.md
6. 계약 설계서: https://github.com/iaynu/lg-thinq-mate/blob/main/docs/iaynu/contract-1.4-design.md
7. 골든셋은 v1로 확장 중이고, 라벨 결정 4건은 끝났습니다.
8. S1·S2 음성 실험의 날짜와 장소는 주인이 정한 뒤 알리겠습니다. 절차서는 docs/iaynu/s1-s2-experiment.md에 있습니다(예정).
9. 질문과 의견은 이 채널이나 이슈로 남겨 주세요.
