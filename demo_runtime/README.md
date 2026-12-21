# Travel 시연 실행

저장소 루트의 `.env`에 기존 키를 설정하고 Python 환경에 FastAPI, uvicorn, websockets, pydantic을 설치한다. `python demo_runtime/run.py`를 실행하고 `http://localhost:5512/travel.html?ride=1`을 연다(주행 시연 패널은 `ride=1`일 때만 켜진다. 설정 창은 `http://localhost:5512/controls.html`). 5512, 8013, 8765 포트가 필요하다. 카카오 지도 JavaScript 키에는 `http://localhost:8765`를 등록해야 한다. 외부 API 키와 저장된 응답은 공유하지 않는다.

시연은 demo16의 고정 날짜와 준비된 구간표를 사용한다. 지도 차량 이동은 시뮬레이션이고 실시간 GPS가 아니다. 코스 비교 선은 장소 연결선이며 도로를 조회하면 현재 시점의 교통을 사용한다. 영업시간과 예보는 데이터 출처 및 시점을 확인해야 한다. 기존 웹 회귀 테스트 중 세 건은 출발 요청, 주행 진행률, 메이트 표정의 기존 코드 형태를 직접 확인하므로 현재 변경과 맞지 않는다. 실제 API와 전체 시나리오 검증이 추가로 필요하다.
