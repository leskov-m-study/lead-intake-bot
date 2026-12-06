import re

from lead_intake.domain.lead import Category


class KeywordClassifier:
    """Choose the first service mentioned, with a fallback for related requests."""

    SERVICES = {
        Category.ONLINE_STORE: r"(?:(?:интернет[- ]?)?магазин|e[- ]?commerce)",
        Category.CRM: r"(?:crm\b|срм\b|битрикс|amo(?:crm)?\b)",
        Category.SEO: r"(?:seo\b|сео\b|продвижен)",
        Category.LANDING_PAGE: r"(?:лендинг|landing\b|одностранич)",
        Category.DESIGN: r"(?:дизайн|макет|фигм)",
        Category.WEBSITE: r"(?:веб[- ]?)?сайт",
    }
    RELATED_SERVICE = re.compile(r"\b(?:автоматизац|интеграц|доработ)")

    async def classify(self, text: str) -> Category | None:
        value = text.casefold().replace("ё", "е")
        category = None
        first_position = len(value)
        for service, pattern in self.SERVICES.items():
            match = re.search(rf"\b{pattern}", value)
            if match and match.start() < first_position:
                category = service
                first_position = match.start()

        if category is None and self.RELATED_SERVICE.search(value):
            return Category.OTHER
        return category
