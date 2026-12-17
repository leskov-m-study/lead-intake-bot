from collections.abc import Callable

from lead_intake.application.ports import UnitOfWork
from lead_intake.application.storage_errors import UserRegistrationError


class RegisterUser:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self,
        telegram_user_id: int,
        username: str | None,
        display_name: str | None = None,
    ) -> None:
        try:
            async with self._uow_factory() as uow:
                await uow.users.register(telegram_user_id, username, display_name)
                await uow.commit()
        except Exception as error:
            raise UserRegistrationError("Could not register Telegram user") from error
