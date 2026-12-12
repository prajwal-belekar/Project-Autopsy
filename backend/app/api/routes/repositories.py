from fastapi import APIRouter, HTTPException

from app.schemas.analysis import Repository
from app.services.repository_service import repository_service

router = APIRouter()


@router.get("/repositories/{repository_id}", response_model=Repository)
async def get_repository(repository_id: str):
    repo_data = await repository_service.get_repository(repository_id)
    if not repo_data:
        raise HTTPException(status_code=404, detail="Repository not found")
    repository = dict(repo_data.get("repository", {}))
    repository["id"] = repository_id
    return repository
