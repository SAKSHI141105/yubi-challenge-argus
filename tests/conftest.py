import os
import sys
from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Deterministic property testing: same examples on every run and machine.
settings.register_profile(
    "ci", derandomize=True, deadline=None, database=None, print_blob=True,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
settings.register_profile("fast", parent=settings.get_profile("ci"), max_examples=40)
settings.load_profile(os.environ.get("ARGUS_HYPOTHESIS_PROFILE", "ci"))


@pytest.fixture(scope="session")
def engine():
    from argus.pipeline import load_engine
    return load_engine()


@pytest.fixture(scope="session")
def tagger(engine):
    return engine.tagger
