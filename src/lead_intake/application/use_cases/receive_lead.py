from collections.abc import Callable

from lead_intake.application.dto.lead import LeadDTO
from lead_intake.application.dto.receive_lead import ReceiveLeadRequest
from lead_intake.application.ports import Classifier, Transcriber, UnitOfWork
from lead_intake.application.storage_errors import LeadSaveError
from lead_intake.domain.lead import Lead, MessageKind


class ReceiveLead:
    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        classifier: Classifier,
        transcriber: Transcriber,
    ) -> None:
        self._uow_factory = uow_factory
        self._classifier = classifier
        self._transcriber = transcriber

    async def execute(self, request: ReceiveLeadRequest) -> LeadDTO | None:
        if request.text is not None:
            text = request.text
            kind = MessageKind.TEXT
            voice_file_id = None
            transcription = None
        else:
            voice_file_id = request.voice_file_id
            assert voice_file_id is not None
            transcription = await self._transcriber.transcribe(voice_file_id)
            text = transcription
            kind = MessageKind.VOICE

        category = await self._classifier.classify(text)
        if category is None:
            return None
        lead = Lead.receive(
            request.telegram_user_id,
            request.username,
            text,
            kind,
            category,
            voice_file_id,
            transcription,
        )
        try:
            async with self._uow_factory() as uow:
                await uow.leads.add(lead)
                await uow.commit()
        except Exception as error:
            raise LeadSaveError("Could not save lead") from error
        return LeadDTO.from_entity(lead)
