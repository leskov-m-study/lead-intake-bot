from dataclasses import dataclass

from lead_intake.adapters.classification.keyword import KeywordClassifier
from lead_intake.application.ports import LeadStatusNotifier, Transcriber
from lead_intake.application.use_cases.change_lead_status import ChangeLeadStatus
from lead_intake.application.use_cases.list_leads import ListLeads
from lead_intake.application.use_cases.receive_lead import ReceiveLead
from lead_intake.application.use_cases.register_user import RegisterUser
from lead_intake.application.use_cases.reply_to_lead import ReplyToLead
from lead_intake.config import Settings
from lead_intake.infrastructure.persistence.postgres import PostgresUnitOfWork


@dataclass(frozen=True, slots=True)
class Application:
    register_user: RegisterUser
    receive_lead: ReceiveLead
    list_leads: ListLeads
    change_lead_status: ChangeLeadStatus
    reply_to_lead: ReplyToLead


async def build_application(
    settings: Settings,
    transcriber: Transcriber,
    status_notifier: LeadStatusNotifier | None = None,
) -> Application:
    def uow_factory() -> PostgresUnitOfWork:
        return PostgresUnitOfWork(settings.database_url)

    classifier = KeywordClassifier()
    return Application(
        register_user=RegisterUser(uow_factory),
        receive_lead=ReceiveLead(uow_factory, classifier, transcriber),
        list_leads=ListLeads(uow_factory),
        change_lead_status=ChangeLeadStatus(uow_factory, status_notifier),
        reply_to_lead=ReplyToLead(uow_factory),
    )
