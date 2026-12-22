import pytest

from agents.grounding import Message, is_grounded


@pytest.mark.parametrize(
    "message, proposed, accepted",
    [
        (
            "I am Egyptian and want to visit Japan",
            "EG",
            True
        ),
        (
            "I'm Egyptian.",
            "Egyptian",
            True
        ),
        (
            "My nationality is Egyptian",
            "Egypt",
            True
        ),
        (
            "Nationality: EG",
            "EG",
            True
        ),
        (
            "My citizenship is Canada.",
            "CA",
            True
        ),
        (
            "I am a citizen of Egypt",
            "EG",
            True
        ),
        (
            "We are South Korean",
            "KR",
            True
        ),
        (
            "British",
            "GB",
            True
        ),
        (
            "I am Egyptian. Can I visit Japan?",
            "EG",
            True
        ),
        (
            "I want to visit Egypt",
            "EG",
            False
        ),
        (
            "Egypt",
            "EG",
            False
        ),
        (
            "I live in Egypt",
            "EG",
            False
        ),
        (
            "I am from Egypt",
            "EG",
            False
        ),
        (
            "I have 50000 Egyptian pounds",
            "EG",
            False
        ),
        (
            "I love Egyptian food",
            "EG",
            False
        ),
        (
            "My friend is Egyptian",
            "EG",
            False
        ),
        (
            "My friend's nationality is Egyptian",
            "EG",
            False
        ),
        (
            "I am not Egyptian",
            "EG",
            False
        ),
        (
            "I am Egyptian and want to visit Japan",
            "JP",
            False
        ),
        (
            "I am Egyptian and Italian",
            "EG",
            False
        ),
        (
            "I am Egyptian",
            "Narnia",
            False
        ),
        (
            "If I am Egyptian, can I go?",
            "EG",
            False
        ),
    ],
)
def test_guest_nationality_grounding(
    message,
    proposed,
    accepted
):
    assert is_grounded(
        "guest_nationality",
        proposed,
        Message(message)
    ) is accepted


def test_currency_does_not_supply_nationality():
    msg = Message(
        "I have 50000 Egyptian pounds for Japan"
    )

    assert is_grounded(
        "budget_currency",
        "EGP",
        msg
    )

    assert is_grounded(
        "country",
        "Japan",
        msg
    )

    assert not is_grounded(
        "guest_nationality",
        "EG",
        msg,
        region_kept=True
    )