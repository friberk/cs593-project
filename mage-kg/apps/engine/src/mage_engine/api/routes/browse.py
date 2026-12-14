"""`GET /api/browse`: the folders a repository can be chosen from, anywhere MAGE can read."""

from fastapi import APIRouter
from mage_core import usecases
from mage_core.browse import (
    DirectoryUnreadable,
    NotADirectory,
    PathNotFound,
)

from mage_engine.api.dependencies import Ports
from mage_engine.api.problems import problem_responses
from mage_engine.api.schemas import DirectoryListingOut, listing_out

router = APIRouter(tags=["browse"])


@router.get(
    "/browse",
    operation_id="browseDirectories",
    responses=problem_responses(DirectoryUnreadable, PathNotFound, NotADirectory),
)
async def browse_directories(ports: Ports, path: str | None = None) -> DirectoryListingOut:
    """The visible sub-folders of `path` (the start folder when omitted): any folder MAGE can
    read. Viewing only: nothing changes."""
    return listing_out(await usecases.browse(ports, path))
