"""End-to-end API tests against a real local git fixture repository.

The acquisition clone is pointed at a tiny git repo created in tmp_path
(no network), driven through the real HTTP surface:
POST /api/analysis -> poll -> every repository endpoint -> persistence
across service instances -> 404 behaviour for unknown repositories.
"""

import os
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def _git(repo: Path, *args, date=None):
    env = os.environ.copy()
    if date:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True, env=env)


@pytest.fixture(scope="module")
def fixture_repo(tmp_path_factory) -> Path:
    repo = tmp_path_factory.mktemp("fixture") / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")

    (repo / "src").mkdir()
    (repo / "tests").mkdir()
    (repo / "src" / "auth.py").write_text(
        '"""Auth helpers."""\n\n\ndef login(user, password):\n'
        "    if not user:\n        return False\n"
        "    if not password:\n        return False\n"
        "    for attempt in range(3):\n"
        "        if attempt > 1 and password:\n"
        "            return validate(password)\n"
        "    return False\n\n\n"
        "def validate(password):\n    # TODO: tighten validation\n    return len(password) > 3\n",
        encoding="utf-8",
    )
    (repo / "src" / "util.py").write_text(
        '"""Utilities."""\n\n\ndef add(a, b):\n    return a + b\n',
        encoding="utf-8",
    )
    (repo / "tests" / "test_util.py").write_text(
        "from src.util import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "feat: initial implementation", date="2026-01-15T10:00:00")

    (repo / "src" / "auth.py").write_text(
        (repo / "src" / "auth.py").read_text(encoding="utf-8") + "\n# FIXME: session expiry handling\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "fix: auth validation edge case", date="2026-02-15T10:00:00")

    (repo / "src" / "util.py").write_text(
        '"""Utilities."""\n\n\ndef add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n',
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "feat: add sub helper", date="2026-03-15T10:00:00")
    return repo


@pytest.fixture(scope="module")
def client(fixture_repo):
    from app.services import repository_service as repo_module
    from app.services.repository_acquisition_service import acquire as real_acquire

    original_acquire = repo_module.acquire
    repo_module.acquire = lambda url: real_acquire(str(fixture_repo))
    try:
        from app.main import app
        with TestClient(app) as test_client:
            yield test_client
    finally:
        repo_module.acquire = original_acquire


@pytest.fixture(scope="module")
def analyzed_repo_id(client) -> str:
    response = client.post("/api/analysis", json={"repository_url": "https://github.com/test/fixture"})
    assert response.status_code == 200, response.text
    analysis_id = response.json()["analysis_id"]

    deadline = time.time() + 60
    job = {}
    while time.time() < deadline:
        job = client.get(f"/api/analysis/{analysis_id}").json()
        if job.get("status") in ("completed", "failed"):
            break
        time.sleep(0.5)
    assert job.get("status") == "completed", f"analysis did not complete: {job}"
    assert job.get("repository_id"), f"completed job must resolve repository_id: {job}"
    assert all(s["status"] == "completed" for s in job.get("steps", [])), job.get("steps")
    return job["repository_id"]


def test_repository_metadata_flat(client, analyzed_repo_id):
    response = client.get(f"/api/repositories/{analyzed_repo_id}")
    assert response.status_code == 200, response.text
    repo = response.json()
    assert repo["id"] == analyzed_repo_id
    assert repo["commits"] >= 3
    assert repo["linesOfCode"] > 0
    assert repo["files"] >= 2


def test_all_endpoints_return_real_fk(client, analyzed_repo_id):
    rid = analyzed_repo_id
    checks = {
        "health": (200, ["overall", "status", "statusSeverity", "metrics", "methodology"]),
        "code-health": (200, ["metrics", "complexityDistribution", "largestFiles", "largestFunctions", "coupling"]),
        "friction": (200, ["score", "level", "factors", "weights", "series"]),
        "git": (200, ["totals", "activity", "classification", "churn", "highChurnFiles", "rework", "recentCommits"]),
        "evolution": (200, ["events", "note", "time_analysis"]),
        "testing": (200, ["testFiles", "sourceFiles", "ratioPct", "suites", "activity", "riskAreas"]),
        "documentation": (200, ["items", "inlineStats", "note"]),
        "debt": (200, ["counts", "register"]),
        "architecture": (200, ["sourceModules", "dependencyEdges", "graphModules", "circular", "highlyCoupled"]),
        "issues": (200, ["open", "closed", "top", "trend"]),
        "pulls": (200, ["open", "merged", "top", "trend"]),
    }
    for suffix, (expected, keys) in checks.items():
        response = client.get(f"/api/repositories/{rid}/{suffix}")
        assert response.status_code == expected, f"{suffix}: {response.status_code} {response.text[:400]}"
        payload = response.json()
        for key in keys:
            assert key in payload, f"{suffix} missing {key}: {payload}"

    for suffix in ("hotspots", "findings", "recommendations"):
        response = client.get(f"/api/repositories/{rid}/{suffix}")
        assert response.status_code == 200, f"{suffix}: {response.status_code} {response.text[:400]}"
        assert isinstance(response.json(), list), suffix

    git = client.get(f"/api/repositories/{rid}/git").json()
    assert git["totals"]["commits"] >= 3
    assert git["classification"], "commit classification must be populated from the real log"
    assert any(c["type"] == "Bug Fix" for c in git["classification"])
    assert git["recentCommits"], "recent commits must come from the real log"

    debt = client.get(f"/api/repositories/{rid}/debt").json()
    assert debt["counts"]["todo"] + debt["counts"]["fixme"] >= 1, debt


def test_hotspots_are_real_files_not_synthetic(client, analyzed_repo_id):
    response = client.get(f"/api/repositories/{analyzed_repo_id}/hotspots")
    paths = {h["path"] for h in response.json()}
    assert "src/auth.py" in paths
    assert "src/auth/auth.py" not in paths  # synthetic fixture path must not leak


def test_file_details(client, analyzed_repo_id):
    response = client.get(f"/api/repositories/{analyzed_repo_id}/files/src/auth.py")
    assert response.status_code == 200, response.text
    details = response.json()
    assert details["path"] == "src/auth.py"
    assert details["loc"] > 0
    assert len(details["history"]) >= 2


def test_persistence_across_service_instances(analyzed_repo_id):
    import asyncio

    from app.services.repository_service import RepositoryService

    data = asyncio.run(RepositoryService().get_repository(analyzed_repo_id))
    assert data is not None
    assert data["files"], "persisted evidence must survive a fresh service instance"


def test_demo_seed_repository(client):
    response = client.get("/api/repositories/project-atlas")
    assert response.status_code == 200, response.text
    hotspots = client.get("/api/repositories/project-atlas/hotspots")
    assert hotspots.status_code == 200
    assert hotspots.json(), "seeded demo repo must serve hotspots"


@pytest.mark.parametrize("suffix", [
    "", "health", "code-health", "friction", "hotspots", "findings", "recommendations",
    "primary-finding", "git", "evolution", "testing", "documentation", "debt",
    "architecture", "issues", "pulls",
])
def test_unknown_repository_404(client, suffix):
    path = f"/api/repositories/does-not-exist{f'/{suffix}' if suffix else ''}"
    response = client.get(path)
    assert response.status_code == 404, f"{path}: {response.status_code} {response.text[:200]}"


def test_unknown_file_404(client, analyzed_repo_id):
    response = client.get(f"/api/repositories/{analyzed_repo_id}/files/nope/missing.py")
    assert response.status_code == 404


def test_invalid_url_rejected(client):
    response = client.post("/api/analysis", json={"repository_url": "not-a-url"})
    assert response.status_code == 400


def test_bare_github_url_accepted(client):
    response = client.post("/api/analysis", json={"repository_url": "github.com/test/fixture"})
    assert response.status_code == 200, response.text
