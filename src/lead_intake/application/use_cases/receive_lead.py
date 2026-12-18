from collections.abc import Callable
from dataclasses import replace
from uuid import UUID, uuid4

from lead_intake.application.dto.lead import LeadDTO
from lead_intake.application.dto.receive_lead import ReceiveLeadRequest
from lead_intake.application.lead_details import extract_details
from lead_intake.application.ports import Classifier, Transcriber, UnitOfWork
from lead_intake.application.storage_errors import LeadSaveError
from lead_intake.domain.attachment import AttachmentUpload
from lead_intake.domain.lead import Category, Lead, MessageKind
from lead_intake.domain.lead_draft import LeadDraft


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

    async def prepare(self, request: ReceiveLeadRequest) -> LeadDraft:
        transcription = None
        text = request.text
        if text is None:
            assert request.voice_file_id is not None
            transcription = await self._transcriber.transcribe(request.voice_file_id)
            text = transcription

        deadline, budget = extract_details(text)
        return LeadDraft(
            token=uuid4().hex,
            username=request.username,
            original_text=text,
            description=text.strip(),
            category=await self.category(text),
            deadline=deadline,
            budget=budget,
            voice_file_id=request.voice_file_id,
            transcription=transcription,
        )

    async def category(self, text: str) -> Category | None:
        return await self._classifier.classify(text)

    async def current(self, chat_id: int, user_id: int) -> LeadDraft | None:
        try:
            async with self._uow_factory() as uow:
                draft = await uow.drafts.get(chat_id, user_id)
                if draft is None:
                    return None
                items = await uow.attachments.list_draft(chat_id, user_id)
                return replace(draft, attachments=items)
        except Exception as error:
            raise LeadSaveError("Could not read draft") from error

    async def save(
        self,
        chat_id: int,
        user_id: int,
        draft: LeadDraft,
        *,
        editing: bool = False,
        upload: AttachmentUpload | None = None,
        remove_attachment: UUID | None = None,
    ) -> LeadDraft | None:
        previous_token = draft.token if editing else None
        if editing:
            draft = replace(draft, token=uuid4().hex)
        try:
            async with self._uow_factory() as uow:
                if not await uow.drafts.save(chat_id, user_id, draft, previous_token):
                    return None
                if upload is not None:
                    await uow.attachments.add(chat_id, user_id, upload)
                if remove_attachment is not None:
                    await uow.attachments.remove(chat_id, user_id, remove_attachment)
                if upload is not None or remove_attachment is not None:
                    draft = replace(
                        draft,
                        attachments=await uow.attachments.list_draft(chat_id, user_id),
                    )
                await uow.commit()
        except Exception as error:
            raise LeadSaveError("Could not save draft") from error
        return draft

    async def cancel(self, chat_id: int, user_id: int, token: str) -> bool:
        try:
            async with self._uow_factory() as uow:
                deleted = await uow.drafts.delete(chat_id, user_id, token)
                await uow.commit()
        except Exception as error:
            raise LeadSaveError("Could not cancel draft") from error
        return deleted

    async def confirm(self, chat_id: int, user_id: int, token: str) -> LeadDTO | None:
        lead_id = str(UUID(hex=token))
        try:
            async with self._uow_factory() as uow:
                draft = await uow.drafts.get(chat_id, user_id, for_update=True)
                if draft is None or draft.token != token or draft.pending is not None:
                    # A retry after a committed confirmation can recover its receipt.
                    lead = await uow.leads.get(lead_id)
                    if lead is not None and lead.telegram_user_id == user_id:
                        return LeadDTO.from_entity(lead)
                    return None
                assert draft.category is not None
                lead = Lead.receive(
                    user_id,
                    draft.username,
                    draft.original_text,
                    MessageKind.VOICE if draft.voice_file_id else MessageKind.TEXT,
                    draft.category,
                    draft.voice_file_id,
                    draft.transcription,
                    description=draft.description,
                    deadline=draft.deadline or None,
                    budget=draft.budget or None,
                    lead_id=lead_id,
                )
                await uow.leads.add(lead)
                await uow.attachments.confirm(chat_id, user_id, lead.id)
                await uow.drafts.delete(chat_id, user_id, token)
                await uow.commit()
        except Exception as error:
            raise LeadSaveError("Could not confirm lead") from error
        return LeadDTO.from_entity(lead)
