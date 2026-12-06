import asyncio

import pytest

from lead_intake.adapters.classification.keyword import KeywordClassifier
from lead_intake.domain.lead import Category


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Хочу сайт для школы", Category.WEBSITE),
        ("Нужен веб-сайт", Category.WEBSITE),
        ("Нужен дизайн для интернет-магазина", Category.DESIGN),
        ("Интернет магазин для цветов", Category.ONLINE_STORE),
        ("Нужен лендинг для школы английского", Category.LANDING_PAGE),
        ("Подключить amoCRM", Category.CRM),
        ("Нужно SEO-продвижение", Category.SEO),
        ("Интеграция с 1С", Category.OTHER),
        ("Нужен сайт с интеграцией с 1С", Category.WEBSITE),
        ("Хочу заказать пиццу", None),
        ("Добрый день!", None),
        ("Мой работодатель — компания Amazon", None),
        ("Подсайт", None),
        ("   ", None),
    ],
)
def test_classification(text, expected):
    assert asyncio.run(KeywordClassifier().classify(text)) == expected
