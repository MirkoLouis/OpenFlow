"""Permission registry: the code-defined catalog every route check and role checklist uses."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from openflow.core import error_catalog
from openflow.core.errors import AppError

Scope = Literal["all", "assigned", "own"]

# Dependencies that the generic "x.<verb> -> x.view" rule does not express.
EXPLICIT_DEPENDENCIES = {
    "evaluation.view_others": ("evaluation.view_own",),
    "role.manage": ("user.view",),
}


@dataclass(frozen=True)
class Permission:
    """One checkable action: stable key, UI area, label, description and prerequisites."""

    key: str
    area: str
    label: str
    description: str
    depends_on: tuple[str, ...] = ()


# (area, key, label, description) in blueprint order.
_CATALOG: tuple[tuple[str, str, str, str], ...] = (
    ("Jobs", "job.view", "View jobs", "See jobs and their details."),
    ("Jobs", "job.create", "Create jobs", "Create new job requisitions."),
    ("Jobs", "job.edit", "Edit jobs", "Change the details of existing jobs."),
    ("Jobs", "job.publish_posting", "Publish postings", "Publish or unpublish a job posting."),
    ("Jobs", "job.close_reopen", "Close and reopen jobs", "Close a job or reopen a closed job."),
    ("Jobs", "job.delete", "Delete jobs", "Permanently delete jobs."),
    (
        "Jobs",
        "job.manage_team",
        "Manage hiring team",
        "Add or remove members of a job's hiring team.",
    ),
    (
        "Candidates",
        "candidate.view",
        "View candidates",
        "See candidate profiles without sensitive data.",
    ),
    (
        "Candidates",
        "candidate.view_sensitive",
        "View sensitive candidate data",
        "See contact details, IDs and salary expectation.",
    ),
    ("Candidates", "candidate.create", "Create candidates", "Add candidates manually."),
    ("Candidates", "candidate.edit", "Edit candidates", "Change candidate profile data."),
    ("Candidates", "candidate.merge", "Merge candidates", "Merge duplicate candidate records."),
    ("Candidates", "candidate.delete", "Delete candidates", "Permanently delete candidates."),
    ("Candidates", "candidate.import", "Import candidates", "Bulk import candidates from files."),
    ("Candidates", "candidate.export", "Export candidates", "Export candidate data to files."),
    (
        "Applications",
        "application.view",
        "View applications",
        "See applications and their history.",
    ),
    (
        "Applications",
        "application.move",
        "Move applications",
        "Move applications between pipeline stages.",
    ),
    (
        "Applications",
        "application.reject",
        "Reject applications",
        "Reject applications with a reason.",
    ),
    (
        "Applications",
        "application.reopen",
        "Reopen applications",
        "Reopen rejected or withdrawn applications.",
    ),
    (
        "Applications",
        "application.withdraw_on_behalf",
        "Withdraw on behalf",
        "Withdraw an application on the candidate's behalf.",
    ),
    (
        "Applications",
        "application.bulk_action",
        "Bulk actions",
        "Apply an action to many applications at once.",
    ),
    (
        "Applications",
        "application.override_gate",
        "Override stage gates",
        "Move past a stage gate; logged with a required reason.",
    ),
    ("Evaluations", "evaluation.submit", "Submit evaluations", "Submit scorecards for candidates."),
    (
        "Evaluations",
        "evaluation.view_own",
        "View own evaluations",
        "See the evaluations one submitted.",
    ),
    (
        "Evaluations",
        "evaluation.view_others",
        "View others' evaluations",
        "See colleagues' evaluations, which can anchor opinions before one's own submission.",
    ),
    (
        "Evaluations",
        "evaluation.edit_after_submit",
        "Edit submitted evaluations",
        "Change an evaluation after it was submitted.",
    ),
    ("Communication", "message.send", "Send messages", "Send an email to a candidate."),
    (
        "Communication",
        "message.bulk_send",
        "Send bulk messages",
        "Send one message to many candidates.",
    ),
    (
        "Communication",
        "message_template.manage",
        "Manage message templates",
        "Create and edit message templates.",
    ),
    (
        "Documents",
        "document.view",
        "View documents",
        "See documents attached to candidates and applications.",
    ),
    (
        "Documents",
        "document.upload",
        "Upload documents",
        "Attach documents to candidates and applications.",
    ),
    ("Documents", "document.generate", "Generate documents", "Generate documents from templates."),
    ("Documents", "document.delete", "Delete documents", "Permanently delete documents."),
    (
        "Documents",
        "document_template.manage",
        "Manage document templates",
        "Create and edit document templates.",
    ),
    ("Process setup", "pipeline.view", "View pipelines", "See hiring pipeline definitions."),
    (
        "Process setup",
        "pipeline.edit_draft",
        "Edit pipeline drafts",
        "Edit draft versions of pipelines.",
    ),
    (
        "Process setup",
        "pipeline.publish",
        "Publish pipelines",
        "Publish a pipeline draft as the live version.",
    ),
    (
        "Process setup",
        "pipeline.migrate_jobs",
        "Migrate jobs between pipelines",
        "Move open jobs to another pipeline version.",
    ),
    ("Process setup", "template.manage", "Manage templates", "Create and edit process templates."),
    (
        "Process setup",
        "form.manage",
        "Manage forms",
        "Create and edit application and scorecard forms.",
    ),
    (
        "Process setup",
        "custom_field.manage",
        "Manage custom fields",
        "Create and edit custom fields.",
    ),
    ("Reports", "report.view", "View reports", "See hiring reports and dashboards."),
    ("Reports", "report.export", "Export reports", "Export report data to files."),
    ("Administration", "user.view", "View users", "See the organization's users and their roles."),
    ("Administration", "user.invite", "Invite users", "Invite new users to the organization."),
    (
        "Administration",
        "user.deactivate",
        "Deactivate users",
        "Deactivate and reactivate user accounts.",
    ),
    (
        "Administration",
        "role.manage",
        "Manage roles",
        "Create, edit and delete roles and their grants.",
    ),
    (
        "Administration",
        "org.settings",
        "Manage organization settings",
        "Change organization-wide settings.",
    ),
    (
        "Administration",
        "integration.manage",
        "Manage integrations",
        "Configure integrations and API access.",
    ),
    ("Administration", "audit_log.view", "View audit log", "Read the audit log."),
    ("Administration", "backup.run", "Run backups", "Start and download backups."),
    (
        "Administration",
        "data_retention.manage",
        "Manage data retention",
        "Configure retention and erasure rules.",
    ),
    (
        "Operations",
        "jobs.view",
        "View background jobs",
        "See queued, failed and dead background jobs.",
    ),
    ("Operations", "jobs.retry", "Retry background jobs", "Requeue dead background jobs."),
)


def _dependencies_for(key: str, all_keys: set[str]) -> tuple[str, ...]:
    """Dependencies of a key: explicit ones, else x.<verb> -> x.view when x.view exists."""
    explicit = EXPLICIT_DEPENDENCIES.get(key)
    if explicit:
        return explicit
    prefix, _, verb = key.partition(".")
    view_key = f"{prefix}.view"
    # x.view itself and keys without a sibling x.view depend on nothing.
    if verb == "view" or view_key not in all_keys:
        return ()
    return (view_key,)


def _build_registry() -> dict[str, Permission]:
    """Assemble the registry from the catalog, deriving dependencies per rule R5."""
    all_keys = {key for _, key, _, _ in _CATALOG}
    return {
        key: Permission(key, area, label, description, _dependencies_for(key, all_keys))
        for area, key, label, description in _CATALOG
    }


REGISTRY: dict[str, Permission] = _build_registry()


def expand_dependencies(keys: Iterable[str]) -> set[str]:
    """Return the keys plus everything they transitively depend on; unknown keys raise."""
    expanded: set[str] = set()
    pending = list(keys)
    # Walk the dependency graph until no new key appears.
    while pending:
        key = pending.pop()
        if key in expanded:
            continue
        if key not in REGISTRY:
            raise AppError(
                error_catalog.AUTHZ_UNKNOWN_PERMISSION_KEY, f"unknown permission key: {key}"
            )
        expanded.add(key)
        pending.extend(REGISTRY[key].depends_on)
    return expanded
