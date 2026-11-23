import pytest

from mycoder.providers.errors import (
    AuthError,
    BadRequestError,
    ContextTooLongError,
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
    err = map_http_error(400, '{"error":{"message":"invalid temperature"}}', [])
    assert type(err) is BadRequestError
    assert "/clear" not in err.hint and "/compact" in err.hint


OPENAI_OVERFLOW = (
    '{"error":{"message":"This model\'s maximum context length is 128000 tokens. However, '
    'your messages resulted in 130512 tokens. Please reduce the length of the messages.",'
    '"type":"invalid_request_error","param":"messages","code":"context_length_exceeded"}}'
)
DEEPSEEK_OVERFLOW = (
    '{"error":{"message":"This model\'s maximum context length is 131072 tokens. However, you '
    'requested 140321 tokens (140321 in the messages, 0 in the completion). Please reduce the '
    'length of the messages or completion.","type":"invalid_request_error","param":null,'
    '"code":"invalid_request_error"}}'
)


@pytest.mark.parametrize("body", [OPENAI_OVERFLOW, DEEPSEEK_OVERFLOW,
                                  '{"error":{"message":"context length exceeded"}}'])
def test_context_overflow_detected(body):
    err = map_http_error(400, body, [])
    assert type(err) is ContextTooLongError
    assert isinstance(err, BadRequestError)  # still a rejected request
    assert err.title == "上下文过长"
    assert "/compact" in err.hint and "/clear" not in err.hint


def test_413_overflow_detected():
    err = map_http_error(413, '{"error":{"message":"prompt is too long"}}', [])
    assert isinstance(err, ContextTooLongError)


def test_overflow_needs_matching_status():
    err = map_http_error(500, OPENAI_OVERFLOW, [])
    assert isinstance(err, ServerError)


def test_overflow_redacts_secret():
    body = '{"error":{"message":"maximum context length exceeded for ' + SECRET + '"}}'
    err = map_http_error(400, body, [SECRET])
    assert isinstance(err, ContextTooLongError)
    assert SECRET not in str(err)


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
