import pytest


@pytest.fixture(autouse=True)
def separate_wishlist(tmp_path, monkeypatch):
    """테스트가 실제로 찜한 장소 파일과 장면 수정 기록(.runtime/gilmok/)을 읽거나 바꾸지 않게 합니다."""
    monkeypatch.setenv("GILMOK_WISHLIST_PATH", str(tmp_path / "wishlist.json"))
    monkeypatch.setenv("GILMOK_SCENE_EDITS_PATH", str(tmp_path / "scene_edits.json"))
