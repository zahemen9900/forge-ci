from importlib.metadata import version

import pytest
from forge_contracts.health import HealthCheck, LiveHealthResponse, ReadyHealthResponse
from pydantic import ValidationError


def test_live_health_defaults():
    assert LiveHealthResponse().model_dump() == dict(
        status="ok", service="forge-ci", version=version("forge-ci")
    )
    assert version("forge-ci") == "0.1.0"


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
