import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from helpers import Proxy, make_settings  # noqa: E402


@pytest.fixture
def proxy() -> Proxy:
    return Proxy(make_settings())


@pytest.fixture
def make_proxy():
    return lambda **overrides: Proxy(make_settings(**overrides))
