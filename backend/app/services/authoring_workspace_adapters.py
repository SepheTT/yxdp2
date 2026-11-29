"""Composition root for the available workspace adapters."""
from app.services import (authoring_workspace_checking, authoring_workspace_document,
                          authoring_workspace_table, authoring_workspace_workflow, authoring_workspace_writing)

ADAPTERS = {adapter.KEY: adapter for adapter in (
    authoring_workspace_writing, authoring_workspace_checking, authoring_workspace_table,
    authoring_workspace_document, authoring_workspace_workflow)}
