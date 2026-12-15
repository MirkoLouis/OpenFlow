"""Demo tour endpoint; only registered when DEMO_TOUR is on (localhost-only, see Settings)."""

from fastapi import APIRouter, Depends, Request

from openflow.core.authz import public_route
from openflow.schemas.demo import DemoOut

router = APIRouter()


@router.get("/demo", dependencies=[Depends(public_route())])
async def demo(request: Request) -> DemoOut:
    """Return the sample password and inbox URL so the login page can show the tour."""
    settings = request.app.state.settings
    # create_app registers this router only when the password is set (Settings guard).
    password = settings.demo_password.get_secret_value() if settings.demo_password else ""
    return DemoOut(password=password, inbox_url=settings.demo_inbox_url)
