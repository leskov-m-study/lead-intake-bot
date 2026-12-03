from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReceiveLeadRequest:
    telegram_user_id: int
    username: str | None
    text: str | None = None
    voice_file_id: str | None = None

    def __post_init__(self) -> None:
        if (self.text is None) == (self.voice_file_id is None):
            raise ValueError("Provide exactly one of text or voice_file_id")
