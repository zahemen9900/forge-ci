"""Read-only metrics for the host as seen by the API process."""

import os
import platform
import shutil
from contextlib import suppress
from pathlib import Path

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from forge_ci.github.auth import access

router = APIRouter(prefix="/api/v1")


class ServerDetails(BaseModel):
    system: str
    architecture: str
    cpus: int | None
    uptime: int | None = None
    load: float | None = None
    memory_total: int | None = None
    memory_available: int | None = None
    disk_total: int | None = None
    disk_free: int | None = None


@router.get("/projects/{project_id}/server")
def server_details(request: Request, response: Response, project_id: int) -> ServerDetails:
    with request.app.state.engine.connect() as db:
        access(request, db, project_id, "admin")
    response.headers["Cache-Control"] = "private, no-store"
    details = ServerDetails(
        system=platform.system(), architecture=platform.machine(), cpus=os.cpu_count()
    )
    with suppress(OSError):
        disk = shutil.disk_usage(request.app.state.settings.resolved_database_path.parent)
        details.disk_total, details.disk_free = disk.total, disk.free
    with suppress(AttributeError, OSError):
        details.load = round(os.getloadavg()[0], 2)
    if details.system == "Linux":
        with suppress(OSError, ValueError, IndexError):
            details.uptime = int(float(Path("/proc/uptime").read_text().split()[0]))
        with suppress(OSError, ValueError, IndexError, KeyError):
            memory = {
                line.split(":")[0]: int(line.split()[1]) * 1024
                for line in Path("/proc/meminfo").read_text().splitlines()
                if line.startswith(("MemAvailable:", "MemTotal:"))
            }
            details.memory_total, details.memory_available = (
                memory["MemTotal"],
                memory["MemAvailable"],
            )
    return details
