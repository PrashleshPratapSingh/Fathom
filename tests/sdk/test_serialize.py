import pytest

from fathom_sdk.serialize import scrub_text, to_jsonable, to_plain


@pytest.mark.parametrize(
    "text, safe",
    [
        ('call(7, api_key="hunter2hunter2")', 'call(7, api_key="[hidden]")'),
        ("password: hunter2", "password: [hidden]"),
        ('{"access_token": "hunter2"}', '{"access_token": "[hidden]"}'),
        ("GET /v1?api_key=hunter2&q=rain", "GET /v1?api_key=[hidden]&q=rain"),
        ("Authorization: Bearer abcdefghijklmnop", "Authorization: Bearer [hidden]"),
        ("postgres://bob:hunter2@db/app", "postgres://[hidden]@db/app"),
        ("max_tokens=5, token_count: 9", "max_tokens=5, token_count: 9"),
        ("the secret to good soup is salt", "the secret to good soup is salt"),
    ],
)
def test_credentials_are_hidden_and_ordinary_text_is_kept(text, safe):
    assert scrub_text(text) == safe


def test_circular_and_unprintable_values_do_not_break_the_program():
    class Broken:
        __slots__ = ()

        def __str__(self):
            raise RuntimeError

    loop = {}
    loop["self"] = loop
    assert to_jsonable(Broken()) == "<Broken>"
    assert "self" in to_jsonable(loop)
    assert to_jsonable(float("nan")) == "nan"


def test_sets_compare_equal_in_every_process():
    words = ["pear", "fig", "apple", "kiwi", "lime", "plum"]  # set order depends on the process
    assert to_plain(set(words)) == ["apple", "fig", "kiwi", "lime", "pear", "plum"]
