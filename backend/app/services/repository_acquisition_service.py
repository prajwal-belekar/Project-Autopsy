"""Repository acquisition service.

Given a GitHub HTTPS URL (or a local path, used by tests), this service
clones the repository with full history, walks the source tree, runs the
appropriate analyzers (Python AST / JavaScript regex), and produces the
evidence dict consumed by every downstream service:

  - repository : flat metadata matching the frontend Repository contract
  - files      : per-file raw signals + analyzer detail (functions, classes,
                 imports, debt markers) keyed to EvidenceAnalysisService
  - monthly    : per-month activity aggregates (real month labels)
  - commits    : chronological raw commit log (Classification, stalls,
                 rework and file history are all derived from this)

History is read with a single `git log --numstat` pass — no per-file
subprocess fan-out.
"""

import os
import re
import shutil
import subprocess
import tempfile
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.utils.git_utils import classify_commit

# Directories never worth analyzing.
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "vendor", ".tox"}
MAX_FILES = 500
MAX_FILE_BYTES = 1_000_000
CLONE_TIMEOUT = 600


def _normalize_extension(ext: str) -> str:
    return ext.lstrip(".").lower() if ext else ""


def _is_python(ext: str) -> bool:
    return _normalize_extension(ext) == "py"


def _is_js_ts(ext: str) -> bool:
    return _normalize_extension(ext) in {"js", "jsx", "ts", "tsx"}


def _language_for(ext: str) -> str:
    ext = _normalize_extension(ext)
    if ext == "py":
        return "Python"
    if ext in {"ts", "tsx"}:
        return "TypeScript"
    if ext in {"js", "jsx"}:
        return "JavaScript"
    return "Other"


def _selector(fpath: str, content: str):
    ext = os.path.splitext(fpath)[1]
    if _is_python(ext):
        from app.analyzers.python_analyzer import PythonAnalyzer
        return PythonAnalyzer(fpath, content)
    if _is_js_ts(ext):
        from app.analyzers.javascript_analyzer import JavaScriptAnalyzer
        return JavaScriptAnalyzer(fpath, content)
    return None


def _count_imports(content: str) -> int:
    return len(re.findall(r"^\s*(?:import\s+[^;\n]*|from\s+[^;\n]*\s+import)", content, re.MULTILINE))


def _has_docstring(content: str) -> bool:
    return bool(re.search(r'"""[\s\S]*?"""', content) or re.search(r"/\*\*\n", content))


def _is_test_path(rel_path: str) -> bool:
    parts = [p.lower() for p in re.split(r"[/\\]", rel_path)]
    stem = parts[-1] if parts else ""
    return (
        "test" in parts[:-1]
        or stem.startswith(("test_", "test."))
        or ".test." in stem
        or ".spec." in stem
        or stem.endswith(("_test.py", "test.ts", "test.tsx", "test.js", "test.jsx"))
    )


def _run_git(repo_path: str, args: List[str], timeout: int = 120) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo_path, capture_output=True, text=True,
        timeout=timeout, errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])} failed: {result.stderr.strip()[:300]}")
    return result.stdout


def _clone(url: str, dest: str) -> bool:
    """Full-history clone (churn/revisions/evolution need the whole log)."""
    try:
        result = subprocess.run(
            ["git", "clone", "--quiet", "--", url, dest],
            capture_output=True, text=True, timeout=CLONE_TIMEOUT,
        )
        return result.returncode == 0
    except Exception:
        return False


def _read_commit_log(repo_path: str) -> List[Dict[str, Any]]:
    """One git-log pass: header per commit + numstat lines per file.

    Commits are returned chronologically (oldest first).
    """
    fmt = "%H%x1f%an%x1f%ae%x1f%ad%x1f%s%x1e"
    out = _run_git(repo_path, ["log", "--all", "--reverse", "--numstat", f"--format={fmt}", "--date=iso"], timeout=300)
    # Line-based parse: a line containing \x1f starts a commit header
    # (terminated by \x1e); following tab-separated lines are its numstat.
    commits: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    for raw_line in out.splitlines():
        line = raw_line.rstrip("\x1e")
        if "\x1f" in line:
            parts = line.split("\x1f")
            if len(parts) < 5:
                current = None
                continue
            commit_hash, author, email, date, message = parts[0], parts[1], parts[2], parts[3], parts[4]
            current = {
                "hash": commit_hash,
                "author": author,
                "email": email,
                "date": date,
                "message": message,
                "type": classify_commit(message),
                "additions": 0,
                "deletions": 0,
                "files": [],
            }
            commits.append(current)
            continue
        if current is None:
            continue
        fields = line.split("\t")
        if len(fields) < 3:
            continue
        try:
            added = int(fields[0]) if fields[0] != "-" else 0
            deleted = int(fields[1]) if fields[1] != "-" else 0
        except ValueError:
            continue
        path = "\t".join(fields[2:])
        current["files"].append({"path": path, "additions": added, "deletions": deleted})
        current["additions"] += added
        current["deletions"] += deleted
    return commits


def _monthly_activity(commits: List[Dict[str, Any]], complexity_by_path: Dict[str, int]) -> List[Dict[str, Any]]:
    by_month: Dict[str, Dict[str, Any]] = {}
    for c in commits:
        month = c["date"][:7]
        row = by_month.setdefault(month, {
            "month": month, "commits": 0, "additions": 0, "deletions": 0, "churn": 0,
            "bug_fixes": 0, "reverts": 0, "testing": 0, "files_changed": 0, "_complexity_sum": 0, "_complexity_n": 0,
        })
        row["commits"] += 1
        row["additions"] += c["additions"]
        row["deletions"] += c["deletions"]
        row["churn"] += c["additions"] + c["deletions"]
        row["files_changed"] += len(c["files"])
        if c["type"] == "Bug Fix":
            row["bug_fixes"] += 1
        if c["type"] == "Revert":
            row["reverts"] += 1
        if c["type"] == "Test" or any(_is_test_path(f["path"]) for f in c["files"]):
            row["testing"] += 1
        for f in c["files"]:
            if f["path"] in complexity_by_path:
                row["_complexity_sum"] += complexity_by_path[f["path"]]
                row["_complexity_n"] += 1
    out = []
    for month in sorted(by_month):
        row = by_month[month]
        n = row.pop("_complexity_n")
        total = row.pop("_complexity_sum")
        row["complexity"] = round(total / n, 2) if n else 0
        out.append(row)
    return out


def acquire(url: str) -> Dict[str, Any]:
    """Clone `url`, analyze, return {repository, files, monthly, commits}."""
    tmpdir = tempfile.mkdtemp(prefix="autopsy_")
    repo_path = os.path.join(tmpdir, "repo")
    try:
        if not _clone(url, repo_path):
            raise RuntimeError("Git clone failed")

        branch = _run_git(repo_path, ["rev-parse", "--abbrev-ref", "HEAD"], timeout=10).strip() or "main"
        commits = _read_commit_log(repo_path)

        # Per-file history aggregates from the single log pass.
        per_file: Dict[str, Dict[str, Any]] = defaultdict(
            lambda: {"additions": 0, "deletions": 0, "revisions": 0, "bug_fixes": 0, "reverts": 0, "last_touched": None}
        )
        for c in commits:
            for f in c["files"]:
                agg = per_file[f["path"]]
                agg["additions"] += f["additions"]
                agg["deletions"] += f["deletions"]
                agg["revisions"] += 1
                agg["last_touched"] = c["date"]
                if c["type"] == "Bug Fix":
                    agg["bug_fixes"] += 1
                if c["type"] == "Revert":
                    agg["reverts"] += 1

        # Source-file inventory (deterministic order, pruned walk).
        source_files: List[str] = []
        for root, dirs, filenames in os.walk(repo_path):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for fname in sorted(filenames):
                ext = os.path.splitext(fname)[1]
                if _is_python(ext) or _is_js_ts(ext):
                    source_files.append(os.path.relpath(os.path.join(root, fname), repo_path).replace(os.sep, "/"))
        source_files.sort()

        files: List[Dict[str, Any]] = []
        loc_by_language: Dict[str, int] = defaultdict(int)
        for rel_path in source_files[:MAX_FILES]:
            fpath = os.path.join(repo_path, rel_path)
            try:
                if os.path.getsize(fpath) > MAX_FILE_BYTES:
                    continue
                with open(fpath, "r", errors="ignore") as fh:
                    content = fh.read()
            except OSError:
                continue
            analyzer = _selector(fpath, content)
            if analyzer is None:
                continue
            result = analyzer.analyze()
            agg = per_file.get(rel_path, {"additions": 0, "deletions": 0, "revisions": 0, "bug_fixes": 0, "reverts": 0, "last_touched": None})
            imports = [
                {"source": i.get("source", ""), "kind": "import", "symbols": i.get("symbols", [])}
                for i in result.get("imports", [])
            ]
            is_test = _is_test_path(rel_path)
            loc = result.get("loc", 0)
            loc_by_language[_language_for(os.path.splitext(rel_path)[1])] += loc
            files.append({
                "path": rel_path,
                "module": rel_path.split("/")[0] if "/" in rel_path else "root",
                "language": _language_for(os.path.splitext(rel_path)[1]),
                "complexity": result.get("complexity", 0),
                "churn": agg["additions"] + agg["deletions"],
                "additions": agg["additions"],
                "deletions": agg["deletions"],
                "revisions": agg["revisions"],
                "bug_fixes": agg["bug_fixes"],
                "reverts": agg["reverts"],
                "test_signal": 80 if is_test else 20,
                "is_test": is_test,
                "modifications": agg["revisions"],
                "loc": loc,
                "debt_count": len(result.get("debt_markers", [])),
                "debt_markers": result.get("debt_markers", []),
                "nesting": result.get("max_nesting", 0),
                "coupling": _count_imports(content),
                "documented": _has_docstring(content),
                "functions": result.get("functions", []),
                "classes": result.get("classes", []),
                "imports": imports,
                "last_touched": agg["last_touched"],
            })

        total_loc = sum(loc_by_language.values()) or 1
        languages = [
            {"name": name, "pct": int(round(loc / total_loc * 100))}
            for name, loc in sorted(loc_by_language.items(), key=lambda kv: -kv[1])
        ]
        if languages:  # fix rounding drift on the largest slice
            drift = 100 - sum(l["pct"] for l in languages)
            languages[0]["pct"] += drift

        dates = [c["date"] for c in commits]
        first = last = None
        if dates:
            try:
                first = datetime.fromisoformat(dates[0])
                last = datetime.fromisoformat(dates[-1])
            except ValueError:
                first = last = None

        repository = {
            "id": "",  # caller fills in the repository id
            "name": url.rstrip("/").replace(".git", "").split("/")[-1].split(os.sep)[-1],
            "url": url,
            "branch": branch,
            "language": languages[0]["name"] if languages else "Unknown",
            "languages": languages,
            "files": len(files),
            "linesOfCode": sum(f["loc"] for f in files),
            "commits": len(commits),
            "contributors": len({c["email"] for c in commits if c["email"]}),
            "activeDays": len({d[:10] for d in dates}),
            "ageMonths": max(1, int(round((last - first).days / 30.44))) if first and last else 0,
            "lastAnalyzedAt": datetime.utcnow().isoformat(),
            "analysisStatus": "complete",
        }

        monthly = _monthly_activity(commits, {f["path"]: f["complexity"] for f in files})
        return {"repository": repository, "files": files, "monthly": monthly, "commits": commits}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
