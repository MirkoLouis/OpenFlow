"""SQLAlchemy models; importing this package registers every table on Base.metadata."""

from openflow.models.application import Application, StageTransition
from openflow.models.audit import AuditLogEntry
from openflow.models.background_job import BackgroundJob, BackgroundJobAttempt
from openflow.models.base import Base
from openflow.models.candidate import Candidate
from openflow.models.document import Document
from openflow.models.job import Job, JobTeamMember
from openflow.models.message_template import EmailMockDelivery, MessageTemplate
from openflow.models.mfa import LoginChallenge, MfaCredential, MfaRecoveryCode
from openflow.models.notification import Notification
from openflow.models.org import Org
from openflow.models.pipeline import FormDefinition, PipelineTemplate, PipelineVersion
from openflow.models.role import Role, RoleGrant, UserRole
from openflow.models.session import UserSession
from openflow.models.submission import FormSubmission
from openflow.models.user import User

__all__ = [
    "Application",
    "AuditLogEntry",
    "BackgroundJob",
    "BackgroundJobAttempt",
    "Base",
    "Candidate",
    "Document",
    "EmailMockDelivery",
    "FormDefinition",
    "FormSubmission",
    "Job",
    "JobTeamMember",
    "LoginChallenge",
    "MessageTemplate",
    "MfaCredential",
    "MfaRecoveryCode",
    "Notification",
    "Org",
    "PipelineTemplate",
    "PipelineVersion",
    "Role",
    "RoleGrant",
    "StageTransition",
    "User",
    "UserRole",
    "UserSession",
]
