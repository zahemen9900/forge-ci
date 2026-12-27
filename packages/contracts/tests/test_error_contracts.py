import pytest
from forge_contracts.errors import ErrorDetail, ErrorResponse
from pydantic import ValidationError

fields = dict(code="not_found", message="Not found", request_id="r1")


def test_envelope():
    assert ErrorResponse(error=ErrorDetail(**fields)).model_dump() == {
        "error": dict(fields, details=None)
    }
    with pytest.raises(ValidationError):
        ErrorResponse(error=fields, extra=True)


@pytest.mark.parametrize(
    "change",
    [
        dict(code="Bad"),
        dict(code="x-y"),
        dict(message=""),
        dict(request_id="x" * 129),
        dict(extra="x"),
    ],
)
def test_error_detail_invalid(change):
    with pytest.raises(ValidationError):
        ErrorDetail(**(fields | change))
