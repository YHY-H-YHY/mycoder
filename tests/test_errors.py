import pytest

from mycoder.providers.errors import (
    AuthError,
    BadRequestError,
    NotFoundError,
    RateLimitError,
    ServerError,
    map_http_error,
    redact,
)

SECRET = "sk-1234567890abcd"


@pytest.mark.parametrize(
    ("status", "cls"),
    [
        (401, AuthError),
        (403, AuthError),
        (404, NotFoundError),
        (429, RateLimitError),
        (500, ServerError),
        (503, ServerError),
        (422, BadRequestError),
    ],
)
def test_status_mapping(status, cls):
    err = map_http_error(status, '{"error":{"message":"boom"}}', [])
    assert type(err) is cls
    assert "boom" in err.detail
    assert err.status == status
    assert err.title and err.hint


def test_400_model_not_exist_is_not_found():
    err = map_http_error(400, '{"error":{"message":"Model Not Exist"}}', [])
    assert isinstance(err, NotFoundError)


def test_400_other_is_bad_request():
    err = map_http_error(400, '{"error":{"message":"context length exceeded"}}', [])
    assert isinstance(err, BadRequestError)


def test_secret_is_redacted():
    body = '{"error":{"message":"Incorrect API key provided: ' + SECRET + '"}}'
    err = map_http_error(401, body, [SECRET])
    assert SECRET not in str(err)
    assert "sk-****abcd" in err.detail


def test_non_json_body():
    err = map_http_error(502, "<html>Bad Gateway</html>", [])
    assert isinstance(err, ServerError)
    assert "Bad Gateway" in err.detail


def test_empty_body():
    err = map_http_error(500, "", [])
    assert err.detail


def test_redact_ignores_empty():
    assert redact("abc", ["", SECRET]) == "abc"
    assert redact(f"x{SECRET}x", [SECRET]) == "xsk-****abcdx"
