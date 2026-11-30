"""Load the import service's real routes without configuration/crawler imports.

Only HTTP transport and database session scheduling are adapted: task SQL uses
the import repository's SQLite fixture; category validation reads the platform's
isolated PostgreSQL schema. No worker, hospital source or real service starts.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import importlib.util
import json
import os
import sys
import time
import unittest
import uuid
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Literal
from unittest.mock import patch

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool


def import_source_root() -> Path:
    configured = os.environ.get("MEDCASE_IMPORT_SOURCE")
    if configured:
        candidates = [Path(configured).expanduser().resolve()]
    else:
        root = Path(__file__).resolve().parents[3]
        candidates = [root.parent / "aimedcase_imp_dev"]
        candidates.extend(parent / "960/ai_case/aimedcase_imp_dev" for parent in root.parents)
    for root in candidates:
        if ((root / "test_task_owner_isolation.py").is_file()
                and (root / "src/medbox/api/routers/tasks.py").is_file()):
            return root
    raise unittest.SkipTest(
        "Import-service source fixture unavailable; set MEDCASE_IMPORT_SOURCE to "
        "its checkout and run backend/.venv/bin/python -m unittest "
        "backend.tests.integration.test_medcase_import.MedcaseImportTest."
        "test_cross_service_signed_task_owner_contract -v"
    )


@contextmanager
def remote_import_service(*, signing_key: str, pg_dsn: str):
    root = import_source_root()
    module_name = "_medcase_import_owner_fixture"
    spec = importlib.util.spec_from_file_location(module_name, root / "test_task_owner_isolation.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {module_name: module}):
        spec.loader.exec_module(module)
        fixture = module.TaskOwnerIsolationTests("test_first_a_then_b_uses_current_owner")
        try:
            # TestClient dispatches on another thread. A single SQLite connection
            # preserves the existing fixture's in-memory database there.
            def sqlite_engine(url):
                return create_engine(url, poolclass=StaticPool, connect_args={"check_same_thread": False})

            with patch.object(module, "create_engine", sqlite_engine):
                fixture.setUp()
            mirror_engine = create_engine(pg_dsn.replace("postgresql://", "postgresql+psycopg://", 1))
            fixture.addCleanup(mirror_engine.dispose)

            @asynccontextmanager
            async def platform_session():
                with Session(mirror_engine) as session:
                    async def execute(statement, parameters):
                        return session.execute(statement, parameters)
                    yield SimpleNamespace(execute=execute)

            async def get_db():
                yield None  # X-Ext-Token's real dependency does not use its DB.

            ns = fixture.ns
            ns.update(
                APIRouter=APIRouter, Depends=Depends, Header=Header, HTTPException=HTTPException,
                Query=Query, status=status, BaseModel=BaseModel, Field=Field, Literal=Literal,
                AsyncSession=AsyncSession, HTTPAuthorizationCredentials=HTTPAuthorizationCredentials,
                security=HTTPBearer(auto_error=False), get_db=get_db, router=APIRouter(),
            )
            module.load_source(ns, "models.py", ["AccessTicket"])
            module.load_source(ns, "api/dependencies/service.py", ["get_access_ticket"])
            module.load_source(ns, "api/routers/tasks.py", [
                "ImportMedicalRecordRequest", "TaskResponse", "TaskListResponse",
                "TaskStatsResponse", "ApiResponse", "get_manager",
            ])
            ns["TaskListResponse"].model_rebuild(_types_namespace=ns)

            categories = ModuleType("medbox.service.medcase_categories")
            categories.__dict__.update(
                base64=base64, hashlib=hashlib, hmac=hmac, json=json, time=time, uuid=uuid,
                HTTPException=HTTPException,
            )
            module.load_source(categories.__dict__, "service/medcase_categories.py", [
                "verify_category_context", "validate_platform_context",
            ])
            config = ModuleType("medbox.config")
            config.current_config = SimpleNamespace(MEDCASE_CATEGORY_SIGNING_KEY=signing_key, Y_ENABLED=True)
            mirror = ModuleType("medbox.db.database_yaozhiyun")
            mirror.get_db_session_context = platform_session
            with patch.dict(sys.modules, {
                "medbox.config": config, "medbox.service": ModuleType("medbox.service"),
                categories.__name__: categories, mirror.__name__: mirror,
            }):
                module.load_source(ns, "api/routers/tasks.py", [
                    "create_import_medical_record_task", "get_tasks", "get_task_stats",
                ])
                app = FastAPI()
                app.include_router(ns["router"], prefix="/aimcapi")
                with TestClient(app) as client:
                    yield SimpleNamespace(client=client, fixture=fixture)
        finally:
            fixture.doCleanups()
