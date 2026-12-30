"""The sign-in step that asks the first owner whether their own account needs MFA."""

from sqlalchemy.ext.asyncio import AsyncSession

from openflow.core import audit
from openflow.core.authz import load_principal
from openflow.core.mfa_policy import MfaPolicy
from openflow.core.mfa_secrets import SecretCipher
from openflow.repositories import login_challenges as challenges_repository
from openflow.repositories import users as users_repository
from openflow.services.auth import LoginResult, start_second_step
from openflow.services.login_challenge import (
    ChallengeIssued,
    challenge_invalid,
    resolve_challenge,
)


async def choose_mfa(
    session: AsyncSession,
    token: str | None,
    required: bool,
    *,
    cipher: SecretCipher,
    ttl_hours: int,
    mfa_required: bool,
) -> LoginResult | ChallengeIssued:
    """Store the answer, then go on as a sign-in with a right password does."""
    challenge, token_hash = await resolve_challenge(session, token, "mfa_choice")
    user_id = challenge.user_id
    # Lock order: user, then challenge. Both are read after the user's lock, so a second answer
    # or an admin who decided meanwhile is seen.
    await users_repository.lock_user(session, user_id)
    if await challenges_repository.lock_live(session, token_hash) is None:
        raise challenge_invalid()
    before = await users_repository.get_mfa_settings(session, user_id)
    if not before.choice_pending:
        raise challenge_invalid()
    policy: MfaPolicy = "required" if required else "not_required"
    await users_repository.set_mfa_policy(session, user_id, policy)
    await challenges_repository.consume(session, token_hash)
    await audit.record(
        session,
        org_id=challenge.org_id,
        actor_id=user_id,
        action="user.mfa_policy_chosen",
        entity_type="user",
        entity_id=user_id,
        data={"mfa_policy_before": before.policy, "mfa_policy_after": policy},
    )
    principal = await load_principal(session, user_id, challenge.org_id)
    return await start_second_step(
        session, principal, mfa_required=mfa_required, cipher=cipher, ttl_hours=ttl_hours
    )
