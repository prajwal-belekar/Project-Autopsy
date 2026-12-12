from collections import defaultdict
from typing import Any, Dict, Optional

from app.services.repository_service import repository_service


class DocumentationService:
    """Documentation inventory grouped by module (docstring/JSDoc heuristic)."""

    async def get_documentation_health(self, repository_id: str) -> Optional[Dict[str, Any]]:
        repo_data = await repository_service.get_repository(repository_id)
        if repo_data is None:
            return None
        files = repo_data.get("files", [])

        by_module: Dict[str, Dict[str, int]] = defaultdict(lambda: {"total": 0, "documented": 0})
        for f in files:
            module = f.get("module") or (f.get("path", "").split("/")[0] if "/" in f.get("path", "") else "root")
            by_module[module]["total"] += 1
            if f.get("documented"):
                by_module[module]["documented"] += 1

        items = []
        documented_count = sum(v["documented"] for v in by_module.values())
        for module in sorted(by_module):
            stats = by_module[module]
            ratio = stats["documented"] / stats["total"] if stats["total"] else 0
            status = "available" if ratio >= 0.8 else ("partial" if ratio > 0 else "none")
            items.append({
                "name": module,
                "status": status,
                "evidence": (
                    f"{stats['documented']} of {stats['total']} source file(s) in {module} "
                    "contain a module/class/function docstring or JSDoc block."
                ),
            })

        total = len(files)
        return {
            "items": items,
            "inlineStats": [
                {"label": "Documented Files", "value": str(documented_count)},
                {"label": "Undocumented Files", "value": str(total - documented_count)},
                {"label": "Source Files", "value": str(total)},
            ],
            "note": (
                "Documentation status is a detection heuristic over docstrings/JSDoc blocks in "
                "analyzed source files; it does not judge documentation quality or coverage "
                "of behavior. README/markdown artifacts are outside this detector."
            ),
        }
