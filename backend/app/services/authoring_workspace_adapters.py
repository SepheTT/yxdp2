"""Composition root for the available workspace adapters."""
from app.services import authoring_workspace_writing

ADAPTERS = {authoring_workspace_writing.KEY: authoring_workspace_writing}
