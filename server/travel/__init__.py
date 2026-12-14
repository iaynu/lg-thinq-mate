"""개발 C 판단 엔진(M4·M5)과 서버 연결 코드.

- engine/, providers/: 순수 계산과 장소 데이터 공급자. 원본은 개발 C 저장소의 travel/(커밋 01b46c8)이다.
- context.py: 추천·코스 함수의 인자에 없는 값(현재 위치, 집, 찜, 장소표)을 여행별로 들고 있는 메모리 문맥.
- bridge.py: 계약(schemas.py) ↔ 엔진 모양 변환과 오류 변환.
서버는 이 패키지를 직접 부르지 않고 stubs.load("m4")(recommend.py), stubs.load("m5")(planner/)로 쓴다.
"""
