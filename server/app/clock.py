"""서버의 시각 출처. 다른 파일은 datetime.now()를 부르지 않고 now()만 쓴다.

M5의 clock.now()를 그대로 부른다. STUB_MODE에 따라 stub이나 진짜 M5가 된다.
"""

from datetime import datetime

import stubs


def now() -> datetime:
    return stubs.load("m5").clock.now()
