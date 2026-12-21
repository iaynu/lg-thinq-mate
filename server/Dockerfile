# 저장소 루트에서 빌드한다(소스 트리 그대로 실행한다. 개발할 때와 같은 폴더 배치):
#   docker build -f server/Dockerfile -t travel-mate-server .
#   docker run --rm -p 8000:8000 --env-file .env travel-mate-server
#
# 패키지(pip install /srv/server)로 깔지 않는다: wheel에는 Path(__file__) 기준으로 읽는 데이터
# (travel/fixtures/aliases/place_aliases.json 등)가 다 들어가지 않아 시작할 때 FileNotFoundError가 난다.
# 그래서 의존 패키지만 설치하고, /srv/server 에서 소스를 그대로 실행한다.
#   /srv/server/...  서버 소스·travel/fixtures·tts/*.txt (compose가 tts_pregen 을 여기 겹쳐 올린다)
#   /srv/fixtures    app/fixtures.py 가 server/../fixtures 로 찾는다
FROM python:3.11-slim

WORKDIR /srv
COPY server/pyproject.toml /srv/server/pyproject.toml
# pyproject.toml 의 dependencies 만 읽어 설치한다(프로젝트 자체는 설치하지 않는다).
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('/srv/server/pyproject.toml','rb'))['project']['dependencies']))" > /tmp/requirements.txt \
    && pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY server/ /srv/server/
COPY fixtures/ /srv/fixtures/

WORKDIR /srv/server
ENV HOST=0.0.0.0 PORT=8000
EXPOSE 8000
# 워커는 1개(상태가 프로세스 메모리에 있다). scripts.serve가 workers=1로 고정한다.
CMD ["python", "-m", "scripts.serve"]
