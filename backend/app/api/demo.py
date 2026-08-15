from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.access.errors import forbidden
from app.config import Settings
from app.demo_runtime import DemoRuntime
from app.schemas.demo import DemoCompileRequest, DemoCompileView, DemoSeedView

router = APIRouter(prefix="/v1/demo", tags=["Demo"])


def get_demo_settings(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


def get_demo_runtime(request: Request) -> DemoRuntime | None:
    return request.app.state.demo_runtime  # type: ignore[no-any-return]


def _require_demo(settings: Settings, runtime: DemoRuntime | None) -> DemoRuntime:
    if not settings.demo_mode or runtime is None:
        raise forbidden("Demo seed operations are disabled")
    return runtime


@router.post("/seed", response_model=DemoSeedView)
async def seed_demo(
    settings: Annotated[Settings, Depends(get_demo_settings)],
    runtime: Annotated[DemoRuntime | None, Depends(get_demo_runtime)],
) -> DemoSeedView:
    state = await _require_demo(settings, runtime).seed_scenario()
    return DemoSeedView.model_validate(state)


@router.post("/compile", response_model=DemoCompileView)
async def compile_demo(
    command: DemoCompileRequest,
    settings: Annotated[Settings, Depends(get_demo_settings)],
    runtime: Annotated[DemoRuntime | None, Depends(get_demo_runtime)],
) -> DemoCompileView:
    selected = _require_demo(settings, runtime)
    version = selected.compile_next(fail=command.fail)
    group = selected.access.group_by_slug("on-prem-devops")
    return DemoCompileView(
        version_id=None if version is None else version.id,
        state=None if version is None else version.state,
        live_version_id=None if group is None else group.live_version_id,
    )
