from dataclasses import dataclass
from pathlib import Path

from lead_intake.adapters.classification.keyword import KeywordClassifier
from lead_intake.application.ports import Transcriber
from lead_intake.application.use_cases.change_lead_status import ChangeLeadStatus
from lead_intake.application.use_cases.list_leads import ListLeads
from lead_intake.application.use_cases.receive_lead import ReceiveLead
from lead_intake.config import Settings
from lead_intake.infrastructure.persistence.sqlite import (
    SqliteUnitOfWork,
    initialize_database,
)


@dataclass(frozen=True, slots=True)
class Application:
    receive_lead: ReceiveLead
    list_leads: ListLeads
    change_lead_status: ChangeLeadStatus


async def build_application(
    settings: Settings,
    transcriber: Transcriber,
) -> Application:
    Path(settings.database_path).parent.mkdir(parents=True, exist_ok=True)
    await initialize_database(settings.database_path)

    def uow_factory() -> SqliteUnitOfWork:
        return SqliteUnitOfWork(settings.database_path)

    classifier = KeywordClassifier()
    return Application(
        receive_lead=ReceiveLead(uow_factory, classifier, transcriber),
        list_leads=ListLeads(uow_factory),
        change_lead_status=ChangeLeadStatus(uow_factory),
    )
