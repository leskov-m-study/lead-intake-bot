from lead_intake.domain.lead import Category


class KeywordClassifier:
    """Small baseline classifier for the service categories offered by the bot."""

    WORDS = {
        Category.ONLINE_STORE: (
            "магазин",
            "ecommerce",
            "e-commerce",
            "интернет-магаз",
        ),
        Category.CRM: ("crm", "срм", "битрикс", "amo"),
        Category.SEO: ("seo", "сео", "продвижен"),
        Category.LANDING_PAGE: ("лендинг", "landing", "одностранич"),
        Category.DESIGN: ("дизайн", "макет", "фигма"),
        Category.WEBSITE: ("сайт", "разработк", "веб-сайт"),
    }
    REQUEST_TERMS = (
        "нужен",
        "нужна",
        "нужно",
        "нужны",
        "хочу",
        "заказать",
        "заказ",
        "сделать",
        "создать",
        "разработать",
        "требуется",
        "ищу исполнителя",
    )

    async def classify(self, text: str) -> Category | None:
        value = text.casefold().replace("ё", "е")
        for category, terms in self.WORDS.items():
            if any(term in value for term in terms):
                return category
        if any(term in value for term in self.REQUEST_TERMS):
            return Category.OTHER
        return None
