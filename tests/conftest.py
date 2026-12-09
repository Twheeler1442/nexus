import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.pop("ANTHROPIC_API_KEY", None)  # tests never call the network

from mnemo.mind import MindConfig, Mnemo  # noqa: E402
from mnemo.text import Encoder  # noqa: E402

T0 = 1767225600.0  # 2026-01-01 00:00 UTC


@pytest.fixture(scope="session")
def enc():
    return Encoder()


@pytest.fixture
def mind(tmp_path, enc):
    return Mnemo(tmp_path / "mind", MindConfig(use_llm=False), seed=0, encoder=enc)


def talk(m, lines, t0=T0, gap=600.0):
    out = None
    for i, line in enumerate(lines):
        out = m.chat(line, ts=t0 + i * gap)
    return out
