[1일차 공지 초안] 개발 A (발송 전 검토용)
1. 서버 Python을 3.11 이상으로 올렸습니다. 로컬은 3.11 또는 3.12로 가상환경을 새로 만들고 pip을 올린 뒤 `pip install -e ".[dev]"`를 다시 하세요. 3.9의 옛 pip은 오류 없이 "Successfully installed UNKNOWN"만 내고 의존성을 안 깝니다. 3.15는 pydantic-core 설치 파일이 없어 쓰지 마세요.
2. 말 이해에 외부 LLM(Claude API)을 연결합니다. 사용자 발화 원문이 Anthropic으로 전송되고, 좌표·주소·ID·후보 이름은 보내지 않습니다. 키는 코드·문서·채팅에 넣지 말고 서버 환경 변수로만 두세요. 키가 없으면 LLM은 꺼지고 규칙만으로 돕니다.
3. 말 이해 제한 시간은 최대 2초입니다. UI에 "처리 중" 표시가 필요하고, LLM이 실패하면 "잘 못 알아들었어요" 되묻기 문장이 나옵니다.
4. 완곡한 승인·종료 말에는 확인 질문이 더 자주 나오며 보기 버튼으로 답할 수 있습니다. 터치 턴의 barge_in은 false로 보냅니다. 음성 승인을 시험할 때는 STUB_MODE를 비우거나 m3,m4,m5,m7로 두세요.
5. 서버를 먼저 배포하세요. 새 화면이 옛 서버에 choice·question_id·PUT mode를 보내면 422·404가 납니다.
6. 팀 질문 문서: https://github.com/iaynu/lg-thinq-mate/blob/main/docs/iaynu/team-questions.md · 계약 설계서: https://github.com/iaynu/lg-thinq-mate/blob/main/docs/iaynu/contract-1.4-design.md
7. 골든셋은 v1로 확장 중이고, 라벨 결정 4건은 끝났습니다.
8. S1·S2 음성 실험의 날짜와 장소는 주인이 정한 뒤 알리겠습니다.
9. 질문과 의견은 이 채널이나 이슈로 남겨 주세요.
