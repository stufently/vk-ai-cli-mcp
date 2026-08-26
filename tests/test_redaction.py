from __future__ import annotations

from vk_ai.redaction import REDACTED, redact, redact_mapping


def test_redacts_sensitive_keys_by_marker_and_at_any_depth() -> None:
    payload = {
        "access_token": "token-value",
        "nested": {
            "captcha_sid": "captcha-id",
            "items": [{"captcha_img": "https://private.example/captcha"}],
        },
    }

    assert redact_mapping(payload) == {
        "access_token": REDACTED,
        "nested": {
            "captcha_sid": REDACTED,
            "items": [{"captcha_img": REDACTED}],
        },
    }


def test_redacts_token_shaped_string_values() -> None:
    token = "vk1.a." + "z" * 60

    assert redact({"message": f"received {token}"}) == {"message": REDACTED}
    assert redact([token]) == [REDACTED]


def test_keeps_non_secret_code_and_key_fields() -> None:
    assert redact({"error_code": 7, "code": 7, "key": "public"}) == {
        "error_code": 7,
        "code": 7,
        "key": "public",
    }


def test_redaction_depth_is_bounded() -> None:
    payload: dict[str, object] = {"value": "public"}
    for _ in range(50):
        payload = {"nested": payload}

    assert REDACTED in str(redact(payload))
