import re

NUMBER = r"\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?"
NUMBER_WORD = (
    r"(?:одна|один|две|два|три|четыре|пять|шесть|семь|восемь|девять|"
    r"десять|(?:один|две|три|четыр|пят|шест|сем|восем|девят)надцать|"
    r"двадцать|тридцать|сорок|пятьдесят|шестьдесят|семьдесят|восемьдесят|"
    r"девяносто|сто|ста|двести|триста|четыреста|пятьсот|шестьсот|семьсот|"
    r"восемьсот|девятьсот|полторы)"
)
AMOUNT_NUMBER = rf"(?:{NUMBER}|{NUMBER_WORD}(?:\s+{NUMBER_WORD}){{0,2}})"
SCALE = r"(?:тыс(?:яч[аиу]?)?\.?|млн\.?|миллион(?:а|ов)?|[кk])"
CURRENCY = r"(?:₽|руб(?:лей|ля|ль|\.)?|р\.|RUB|USD|EUR|доллар(?:ов|а)?|евро|\$|€)"
AMOUNT = rf"(?:[$€]\s*)?{AMOUNT_NUMBER}(?:\s*{SCALE})?(?:\s*{CURRENCY})?"
AMOUNT_RANGE = rf"{AMOUNT}(?:\s*(?:[-–—]|до)\s*{AMOUNT})?"
BUDGET_HINT = re.compile(
    rf"\b(?:бюджет(?:ом)?|стоимость|цена|сумма|оплата)\s*[:=–—-]?\s*"
    rf"((?:(?:до|от|около|примерно)\s+)?{AMOUNT_RANGE})(?![\w])",
    re.IGNORECASE,
)
BUDGET_AMOUNT = re.compile(
    rf"(?<![\w.,])((?:(?:до|от|около|примерно)\s+)?"
    rf"(?:{AMOUNT}\s*(?:[-–—]|до)\s*)?"
    rf"(?:{AMOUNT_NUMBER}\s*(?:{SCALE}(?:\s*{CURRENCY})?|{CURRENCY})|"
    rf"[$€]\s*{AMOUNT_NUMBER}))(?!\w)",
    re.IGNORECASE,
)

MONTH = (
    r"(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|"
    r"октября|ноября|декабря)"
)
DAY = r"(?:0?[1-9]|[12]\d|3[01])"
DATE = (
    rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|{DAY}[./](?:0?[1-9]|1[0-2])"
    rf"(?:[./]\d{{2,4}})?|{DAY}\s+{MONTH}(?:\s+\d{{4}})?)"
)
WEEKDAY = (
    r"(?:понедельник[ау]?|вторник[ау]?|сред[уеы]|четверг[ау]?|"
    r"пятниц[уеы]|суббот[уеы]|воскресень[еяю])"
)
PERIOD = (
    r"(?:\d+(?:\s*[-–—]\s*\d+)?|один|одну|две|два|три|четыре|пять)?\s*"
    r"(?:час(?:а|ов)?|день|дня|дней|недел(?:ю|и|ь|я)|месяц(?:а|ев)?)"
)
DEADLINE = re.compile(
    rf"\b((?:(?:до|к|на)\s+(?:{DATE}|(?:следующ\w+\s+)?{WEEKDAY}|"
    rf"(?:конца|концу)\s+(?:дня|недели|месяца|года|{MONTH})|{MONTH}|{DAY}[-‑]му)|"
    rf"(?:до|к)\s+(?:вечера|вечеру|утра|утру)|"
    rf"(?:за|через|в течение|не позднее чем через)\s+{PERIOD}|"
    rf"(?:срок|дедлайн)(?:\s*[:=–—-]\s*|\s+)(?:{DATE}|{PERIOD}|{WEEKDAY})|"
    rf"{DATE}|послезавтра|завтра|сегодня))(?!\w|[./]\d)",
    re.IGNORECASE,
)
UNKNOWN_BUDGET = re.compile(
    r"\bбюджет\s*[:=–—-]?\s*(?:пока\s+)?(?:не знаю|не определ[её]н|неизвестен)",
    re.IGNORECASE,
)
UNKNOWN_DEADLINE = re.compile(
    r"\b(?:срок|дедлайн)\s*[:=–—-]?\s*(?:пока\s+)?"
    r"(?:не знаю|не определ[её]н|неизвестен)",
    re.IGNORECASE,
)


def extract_details(text: str) -> tuple[str | None, str | None]:
    budget = BUDGET_HINT.search(text) or BUDGET_AMOUNT.search(text)
    deadline = next(
        (
            match
            for match in DEADLINE.finditer(text)
            if budget is None or not budget.start() <= match.start() < budget.end()
        ),
        None,
    )
    return (
        _detail(deadline, UNKNOWN_DEADLINE.search(text)),
        _detail(budget, UNKNOWN_BUDGET.search(text)),
    )


def _detail(match: re.Match[str] | None, unknown: re.Match[str] | None) -> str | None:
    if match is not None:
        return match.group(1).strip()
    return "" if unknown else None
