"""Checks wire format. This milestone has no network check writer."""

from typing import Literal

import httpx


def queued(lane: str, head: str, url: str | None) -> dict[str, str]:
    payload = {"name": "Forge CI / " + lane, "head_sha": head, "status": "queued"}
    if url:
        payload["details_url"] = url
    return payload


def simulate(
    repo: str,
    lane: str,
    head: str,
    url: str,
    transport: httpx.MockTransport,
    *,
    conclusion: Literal["success", "failure", "cancelled"],
) -> None:
    if not isinstance(transport, httpx.MockTransport):
        raise ValueError("Mock transport required")
    path = f"/repos/{repo}/check-runs"
    with httpx.Client(
        base_url="https://api.github.com", transport=transport, trust_env=False
    ) as client:
        created = client.post(path, json=queued(lane, head, url)).raise_for_status()
        target = f"{path}/{created.json()['id']}"
        client.patch(target, json={"status": "in_progress"}).raise_for_status()
        client.patch(
            target, json={"status": "completed", "conclusion": conclusion}
        ).raise_for_status()
