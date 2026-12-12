"""wheel에 저장소 루트의 fixtures/(REST 고정 데이터, WS 녹화)를 app/fixtures_data/로 넣는다."""

import shutil
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py

SOURCE = Path(__file__).resolve().parent.parent / "fixtures"


class BuildPy(build_py):
    def run(self):
        super().run()
        if not (SOURCE / "api" / "stub_data.json").is_file():
            raise SystemExit("fixtures/api/stub_data.json을 찾지 못해 wheel을 만들 수 없습니다: " + str(SOURCE))
        target = Path(self.build_lib) / "app" / "fixtures_data"
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(SOURCE, target, ignore=shutil.ignore_patterns("__pycache__"))


setup(cmdclass={"build_py": BuildPy})
