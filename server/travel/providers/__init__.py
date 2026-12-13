"""M7 장소 데이터 계층(개발 B 구현). 인터페이스는 개발 C가 정한다.

지금은 키 없이 도는 fixture 공급자만 있다. 카카오(장소·경로)와 기상청(예보)은 이 폴더에 interface.Providers를
구현해 넣고 travel/context.py의 make_providers에서 고른다.
"""
from .fixture import FixtureError, FixtureProviders, check_fixture, fixture_name
from .interface import (Area, PlaceHit, PreloadedPlace, ProviderError, Providers, RouteCell, RouteMatrix)

__all__ = ["FixtureProviders", "FixtureError", "check_fixture", "fixture_name", "Area", "PlaceHit", "PreloadedPlace", "ProviderError", "Providers", "RouteCell",
           "RouteMatrix"]
