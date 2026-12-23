"""Path-jailed read-only deliverables listing and safe file reading."""
from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any

MAX_PREVIEW_BYTES = 16 * 1024 * 1024
CATEGORIES = ("cad", "drawings", "optomech", "reports", "rfq", "out")
_FORBIDDEN_PROJECT_DIRS = frozenset({"workbench_service"})
PREVIEW_KINDS = {
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".svg": "image",
    ".webp": "image",
    ".md": "markdown",
    ".txt": "text",
    ".log": "text",
    ".csv": "text",
    ".json": "json",
    ".dxf": "cad",
    ".step": "cad",
    ".stp": "cad",
    ".iges": "cad",
    ".igs": "cad",
    ".stl": "cad",
    ".sldprt": "cad",
    ".sldasm": "cad",
    ".zmx": "optical",
    ".zos": "optical",
}


class DeliverableError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _project_root(output_root: Path, project_name: str | None) -> Path:
    if not project_name or any(sep in project_name for sep in ("/", "\\", "..")):
        raise DeliverableError("DELIVERABLE_PROJECT_INVALID", "请先激活有效的工程项目", 400)
    clean_name = project_name.strip()
    if not clean_name or clean_name.startswith(".") or clean_name.lower() in _FORBIDDEN_PROJECT_DIRS:
        raise DeliverableError("DELIVERABLE_PROJECT_FORBIDDEN", "禁止访问内部或隐藏目录", 403)
    base = output_root.resolve()
    target = (base / clean_name).resolve()
    if (
        not target.is_relative_to(base)
        or target == base
        or target.name.startswith(".")
        or target.name.lower() in _FORBIDDEN_PROJECT_DIRS
    ):
        raise DeliverableError("DELIVERABLE_PROJECT_INVALID", "工程路径越界", 403)
    return target


def list_deliverables(output_root: Path, project_name: str | None) -> dict[str, Any]:
    if not project_name:
        return {"status": "unavailable", "message": "当前没有活动工程", "files": []}
    project_dir = _project_root(output_root, project_name)
    if not project_dir.is_dir():
        return {"status": "success", "project_name": project_name, "project_dir": str(project_dir), "files": []}

    files: list[dict[str, Any]] = []
    scan_dirs: list[tuple[str, Path]] = [("root", project_dir)] + [
        (cat, project_dir / cat) for cat in CATEGORIES if (project_dir / cat).is_dir()
    ]
    for category, folder in scan_dirs:
        iterator = folder.iterdir() if category == "root" else folder.rglob("*")
        for entry in iterator:
            if not entry.is_file():
                continue
            resolved = entry.resolve()
            if not resolved.is_relative_to(project_dir):
                continue
            rel = resolved.relative_to(project_dir).as_posix()
            rel_parts = Path(rel).parts
            if rel.startswith("recovery/") or any(p.startswith(".") or p.lower() in _FORBIDDEN_PROJECT_DIRS for p in rel_parts):
                continue
            stat = resolved.stat()
            ext = resolved.suffix.lower()
            files.append({
                "name": resolved.name,
                "rel_path": rel,
                "abs_path": str(resolved),
                "category": category,
                "extension": ext,
                "preview_kind": PREVIEW_KINDS.get(ext, "binary"),
                "size_bytes": stat.st_size,
                "modified_at": stat.st_mtime,
            })

    files.sort(key=lambda item: (item["category"], -item["modified_at"], item["name"]))
    return {
        "status": "success",
        "project_name": project_name,
        "project_dir": str(project_dir),
        "files": files[:300],
    }


def list_deliverable_projects(output_root: Path) -> dict[str, Any]:
    """List read-only project workspaces under output_root with deliverable counts."""
    base = output_root.resolve()
    if not base.is_dir():
        return {"status": "success", "output_root": str(base), "projects": []}

    projects: list[dict[str, Any]] = []
    for entry in base.iterdir():
        if not entry.is_dir() or entry.name.startswith(".") or entry.name.lower() in _FORBIDDEN_PROJECT_DIRS:
            continue
        resolved = entry.resolve()
        if not resolved.is_relative_to(base):
            continue
        cat_counts: dict[str, int] = {}
        latest_mtime = resolved.stat().st_mtime
        total_files = 0
        scan_dirs: list[tuple[str, Path]] = [("root", resolved)] + [
            (cat, resolved / cat) for cat in CATEGORIES if (resolved / cat).is_dir()
        ]
        for cat, folder in scan_dirs:
            iterator = folder.iterdir() if cat == "root" else folder.rglob("*")
            for item in iterator:
                if not item.is_file():
                    continue
                try:
                    rel = item.resolve().relative_to(resolved).as_posix()
                except ValueError:
                    continue
                if rel.startswith("recovery/"):
                    continue
                total_files += 1
                cat_counts[cat] = cat_counts.get(cat, 0) + 1
                mt = item.stat().st_mtime
                if mt > latest_mtime:
                    latest_mtime = mt
        if total_files > 0:
            projects.append({
                "project_name": entry.name,
                "total_files": total_files,
                "categories": cat_counts,
                "modified_at": latest_mtime,
            })

    projects.sort(key=lambda p: (-p["modified_at"], p["project_name"]))
    return {
        "status": "success",
        "output_root": str(base),
        "projects": projects[:80],
    }


def read_deliverable_file(output_root: Path, project_name: str | None, rel_path: str) -> tuple[bytes, str, str]:
    project_dir = _project_root(output_root, project_name)
    rel_parts = Path(rel_path).parts if rel_path else ()
    if (
        not rel_path
        or "\\" in rel_path
        or rel_path.startswith("/")
        or ".." in rel_parts
        or any(p.startswith(".") or p.lower() in _FORBIDDEN_PROJECT_DIRS for p in rel_parts)
    ):
        raise DeliverableError("DELIVERABLE_PATH_INVALID", "非法交付物路径", 403)
    target = (project_dir / rel_path).resolve()
    if not target.is_relative_to(project_dir) or not target.is_file():
        raise DeliverableError("DELIVERABLE_NOT_FOUND", "交付物不存在或不可访问", 404)
    size = target.stat().st_size
    if size > MAX_PREVIEW_BYTES:
        raise DeliverableError("DELIVERABLE_TOO_LARGE", "文件超过 16 MiB 在线预览限制", 413)
    ext = target.suffix.lower()
    mime = {
        ".md": "text/markdown; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".txt": "text/plain; charset=utf-8",
        ".log": "text/plain; charset=utf-8",
        ".csv": "text/csv; charset=utf-8",
        ".svg": "image/svg+xml; charset=utf-8",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }.get(ext) or (mimetypes.guess_type(target.name)[0] or "application/octet-stream")
    return target.read_bytes(), mime, PREVIEW_KINDS.get(ext, "binary")
