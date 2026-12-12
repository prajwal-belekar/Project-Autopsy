import os
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set

from app.services.repository_service import repository_service

EXTENSIONS = [".py", ".ts", ".tsx", ".js", ".jsx"]


def _module_of(path: str) -> str:
    return path.split("/")[0] if "/" in path else "root"


class ArchitectureService:
    """Module graph reconstructed from resolved intra-repository imports."""

    async def get_architecture(self, repository_id: str) -> Optional[Dict[str, Any]]:
        repo_data = await repository_service.get_repository(repository_id)
        if repo_data is None:
            return None
        files = repo_data.get("files", [])
        if not files:
            return {
                "sourceModules": 0, "dependencyEdges": 0, "graphModules": [],
                "circular": [], "highlyCoupled": [],
                "summary": "No source files available for architecture analysis.",
                "inferenceNote": "Run analysis to populate architecture data.",
            }

        edges = self._resolve_edges(files)  # (src_file, dst_file) pairs

        modules: Dict[str, Dict[str, Any]] = {}
        for f in files:
            module = f.get("module") or _module_of(f.get("path", ""))
            entry = modules.setdefault(module, {"name": module, "files": 0, "loc": 0, "dependsOn": set()})
            entry["files"] += 1
            entry["loc"] += f.get("loc", 0)

        fan_in_files: Dict[str, Set[str]] = defaultdict(set)
        fan_out_files: Dict[str, Set[str]] = defaultdict(set)
        module_edges: Dict[str, Set[str]] = defaultdict(set)
        for src, dst in edges:
            sm, dm = _module_of(src), _module_of(dst)
            fan_out_files[sm].add(dst)
            fan_in_files[dm].add(src)
            if sm != dm:
                module_edges[sm].add(dm)
                modules.setdefault(sm, {"name": sm, "files": 0, "loc": 0, "dependsOn": set()})
                modules.setdefault(dm, {"name": dm, "files": 0, "loc": 0, "dependsOn": set()})
                modules[sm]["dependsOn"].add(dm)

        graph_modules = [
            {
                "id": m["name"], "name": m["name"], "layer": "implementation",
                "files": m["files"], "loc": m["loc"],
                "dependsOn": sorted(m["dependsOn"]),
            }
            for m in sorted(modules.values(), key=lambda x: x["name"])
        ]

        circular = []
        for i, cycle in enumerate(self._strongly_connected(module_edges), 1):
            circular.append({
                "id": f"cycle-{i}",
                "cycle": sorted(cycle),
                "severity": "high" if len(cycle) > 2 else "medium",
                "introduced": "unknown",
                "note": f"Import cycle among modules: {', '.join(sorted(cycle))}.",
            })

        max_fan = max((len(fan_in_files.get(m, set())) + len(fan_out_files.get(m, set())) for m in modules), default=1) or 1
        highly_coupled = []
        for name in modules:
            fan_in, fan_out = len(fan_in_files.get(name, set())), len(fan_out_files.get(name, set()))
            total = fan_in + fan_out
            if total == 0:
                continue
            ratio = total / max_fan
            highly_coupled.append({
                "id": f"coupled-{name}", "name": name,
                "fanIn": fan_in, "fanOut": fan_out,
                "risk": "high" if ratio >= 0.6 else ("medium" if ratio >= 0.3 else "low"),
            })
        highly_coupled.sort(key=lambda r: r["fanIn"] + r["fanOut"], reverse=True)

        return {
            "sourceModules": len(modules),
            "dependencyEdges": len(edges),
            "graphModules": graph_modules,
            "circular": circular,
            "highlyCoupled": highly_coupled,
            "summary": (
                f"{len(modules)} modules (top-level directories) and {len(edges)} resolved "
                "intra-repository import edges detected."
            ),
            "inferenceNote": (
                "Modules are inferred from top-level directories; edges are imports that "
                "resolve to files inside this repository. External packages are excluded. "
                "Cycles are strongly-connected components of the module import graph."
            ),
        }

    def _resolve_edges(self, files: List[Dict[str, Any]]) -> List[tuple]:
        paths = {f.get("path", "") for f in files}
        by_stem: Dict[str, List[str]] = defaultdict(list)
        for p in paths:
            stem = os.path.splitext(os.path.basename(p))[0]
            by_stem[stem].append(p)
        edges: List[tuple] = []
        seen = set()
        for f in files:
            src = f.get("path", "")
            for imp in f.get("imports", []) or []:
                source = str(imp.get("source", "")).strip()
                if not source:
                    continue
                target = self._resolve_one(src, source, paths, by_stem)
                if target and target != src and (src, target) not in seen:
                    seen.add((src, target))
                    edges.append((src, target))
        return edges

    def _resolve_one(self, src: str, source: str, paths: Set[str], by_stem: Dict[str, List[str]]) -> Optional[str]:
        candidates: List[str] = []
        if source.startswith("."):
            base = os.path.normpath(os.path.join(os.path.dirname(src), source)).replace(os.sep, "/")
            candidates += [base + ext for ext in EXTENSIONS]
            candidates += [f"{base}/index{ext}" for ext in EXTENSIONS]
            candidates.append(base)
        else:
            dotted = source.replace(".", "/")  # Python dotted module -> path
            candidates += [dotted + ext for ext in EXTENSIONS]
            candidates += [f"src/{dotted}{ext}" for ext in EXTENSIONS]
            candidates.append(source)
        for c in candidates:
            if c in paths:
                return c
        # Suffix / stem fallback (e.g. `from auth import x`, `import lib.utils`).
        stem = source.split(".")[-1].split("/")[-1]
        matches = by_stem.get(stem, [])
        if len(matches) == 1:
            return matches[0]
        suffix_matches = [p for p in paths if p.endswith("/" + candidates[0]) or p == candidates[0]] if candidates else []
        return suffix_matches[0] if len(suffix_matches) == 1 else None

    def _strongly_connected(self, edges: Dict[str, Set[str]]) -> List[Set[str]]:
        """Tarjan SCC; returns components with size > 1 or a self-loop."""
        index_counter = [0]
        stack: List[str] = []
        lowlink: Dict[str, int] = {}
        index: Dict[str, int] = {}
        on_stack: Dict[str, bool] = {}
        result: List[Set[str]] = []

        def strongconnect(v: str):
            index[v] = index_counter[0]
            lowlink[v] = index_counter[0]
            index_counter[0] += 1
            stack.append(v)
            on_stack[v] = True
            for w in sorted(edges.get(v, set())):
                if w not in index:
                    strongconnect(w)
                    lowlink[v] = min(lowlink[v], lowlink[w])
                elif on_stack.get(w):
                    lowlink[v] = min(lowlink[v], index[w])
            if lowlink[v] == index[v]:
                component = set()
                while True:
                    w = stack.pop()
                    on_stack[w] = False
                    component.add(w)
                    if w == v:
                        break
                if len(component) > 1 or v in edges.get(v, set()):
                    result.append(component)

        for v in list(edges.keys()):
            if v not in index:
                strongconnect(v)
        return result
