import tomllib
from importlib.metadata import version
from pathlib import Path

import pytest
from forge_contracts.health import HealthCheck, LiveHealthResponse, ReadyHealthResponse
from pydantic import ValidationError


def test_live_health_defaults():
    assert LiveHealthResponse().model_dump() == dict(
        status="ok", service="forge-ci", version=version("forge-ci")
    )
    project = tomllib.loads((Path(__file__).parents[3] / "pyproject.toml").read_text())
    assert version("forge-ci") == project["project"]["version"]


@pytest.mark.parametrize("status", ["ok", "unavailable"])
def test_ready(status):
    check = HealthCheck(name="database", status=status)
    assert ReadyHealthResponse(status=status, checks=[check]).checks == [check]


@pytest.mark.parametrize(
    "change", [dict(status="down"), dict(name=""), dict(foo=1), dict(detail="x" * 201)]
)
def test_invalid_check(change):
    with pytest.raises(ValidationError):
        HealthCheck(**(dict(name="database", status="ok") | change))


db = dict(name="database", status="ok")


@pytest.mark.parametrize(
    "checks", [[], [db, db], [dict(db, name="other")], [dict(db, status="unavailable")]]
)
def test_invalid_aggregate(checks):
    with pytest.raises(ValidationError):
        ReadyHealthResponse(status="ok", checks=checks)
