"""Response model of the demo tour endpoint."""

from pydantic import BaseModel


class DemoOut(BaseModel):
    """What the web app needs to run the tour: the sample password and the mail inbox URL."""

    password: str
    inbox_url: str
