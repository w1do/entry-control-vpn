"""SSE-поток задачи: id события строковый, иначе sse_starlette не склеит ответ."""

from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from app.core.db import create_all, dispose_engine, get_session_factory, init_engine
from app.models.ops import Job, JobEvent
from app.services.jobs import stream_job_events
from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD, make_settings


def _prepare(tmp_path, *, status: str = "succeeded", events: int = 2) -> tuple[object, int]:
    settings = make_settings(tmp_path)

    async def run() -> int:
        init_engine(settings)
        await create_all()
        async with get_session_factory()() as db:
            job = Job(type="provision", status=status, payload_json={})
            db.add(job)
            await db.flush()
            for seq in range(1, events + 1):
                db.add(JobEvent(job_id=job.id, seq=seq, step="step", message=f"шаг {seq}"))
            await db.commit()
            return job.id

    job_id = asyncio.run(run())
    asyncio.run(dispose_engine())
    return settings, job_id


def test_stream_events_have_string_id(tmp_path) -> None:
    settings, job_id = _prepare(tmp_path)

    async def collect() -> list[dict]:
        init_engine(settings)
        try:
            return [
                chunk
                async for chunk in stream_job_events(
                    get_session_factory(), job_id, poll_interval=0.01
                )
            ]
        finally:
            await dispose_engine()

    chunks = asyncio.run(collect())
    progress = [chunk for chunk in chunks if chunk.get("event") == "progress"]
    assert [chunk["id"] for chunk in progress] == ["1", "2"]
    assert all(isinstance(chunk["id"], str) for chunk in progress)
    assert chunks[-1]["event"] == "done"


def test_stream_endpoint_serves_sse(tmp_path) -> None:
    settings, job_id = _prepare(tmp_path)

    from app.main import create_app

    with TestClient(create_app(settings)) as client:
        login = client.post(
            "/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
        )
        assert login.status_code == 200, login.text
        with client.stream("GET", f"/api/v1/jobs/{job_id}/stream") as response:
            assert response.status_code == 200
            body = "".join(response.iter_text())

    assert "id: 1" in body
    assert "event: progress" in body
    assert "event: done" in body
