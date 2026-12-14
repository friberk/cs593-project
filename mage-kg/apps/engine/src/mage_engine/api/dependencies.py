"""What routes take from the app: the ports the composition root wired (`app.state.ports`)."""

from typing import Annotated

from fastapi import Depends, Request
from mage_core.usecases import AppPorts


def _ports(request: Request) -> AppPorts:
    ports: AppPorts = request.app.state.ports
    return ports


Ports = Annotated[AppPorts, Depends(_ports)]
