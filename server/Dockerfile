# 저장소 루트에서 빌드한다(wheel이 루트의 fixtures/ 를 함께 넣는다):
#   docker build -f server/Dockerfile -t travel-mate-server .
#   docker run --rm -p 8000:8000 --env-file .env travel-mate-server
FROM python:3.11-slim

WORKDIR /srv
COPY server/ /srv/server/
COPY fixtures/ /srv/fixtures/
RUN pip install --no-cache-dir /srv/server

ENV HOST=0.0.0.0 PORT=8000
EXPOSE 8000
# 워커는 1개(상태가 프로세스 메모리에 있다). scripts.serve가 workers=1로 고정한다.
CMD ["python", "-m", "scripts.serve"]
