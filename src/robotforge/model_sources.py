"""Official robot model files, pinned and verified.

A model manifest (``catalog/models/<robot>.json``) records, for each
official description a robot is checked against, the upstream
repository, the exact commit, the licence (with the licence file's own
hash as evidence) and the sha256 of every file the model needs. The
manifest is written once by ``tools/import_g1_mujoco.py`` from the
upstream files themselves; nothing in it is typed by hand.

``ensure_local`` then fetches those files into a local cache
(``ROBOTFORGE_MODEL_CACHE``, default ``~/.cache/robotforge/models``) and
refuses any file whose hash does not match. The meshes stay out of the
repository: only the manifest is committed.

Standard library only.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from .catalog import _catalog_dir

RAW = "https://raw.githubusercontent.com/{owner_repo}/{commit}/{path}"


class ModelSourceError(RuntimeError):
    """A pinned file is missing, unreachable or does not match its hash."""


def manifest_path(robot: str) -> Path:
    return _catalog_dir() / "models" / f"{robot}.json"


def load_manifest(robot: str) -> dict:
    path = manifest_path(robot)
    if not path.is_file():
        raise ModelSourceError(f"no model manifest for {robot!r} at {path}")
    return json.loads(path.read_text())


def cache_dir() -> Path:
    env = os.environ.get("ROBOTFORGE_MODEL_CACHE")
    return Path(env) if env else Path.home() / ".cache" / "robotforge" / "models"


def _owner_repo(repo_url: str) -> str:
    return repo_url.rstrip("/").removeprefix("https://github.com/")


def raw_url(source: dict, rel_path: str) -> str:
    return RAW.format(owner_repo=_owner_repo(source["repo"]),
                      commit=source["commit"], path=rel_path)


def source_dir(source: dict, root: Path | None = None) -> Path:
    """Where one source's files live in the cache: <repo>@<commit>/."""
    root = root or cache_dir()
    return root / f"{_owner_repo(source['repo']).replace('/', '__')}@{source['commit']}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: Path, timeout: float = 60.0,
             attempts: int = 6) -> None:
    """Fetch one file; on HTTP 429/5xx wait (Retry-After, else 2^n s)
    and try again, since raw.githubusercontent.com rate-limits bursts."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    for n in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r, \
                    open(tmp, "wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
            tmp.replace(dest)
            return
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500 or n == attempts - 1:
                raise ModelSourceError(f"{url}: HTTP {e.code}") from e
            wait = e.headers.get("Retry-After")
            time.sleep(float(wait) if wait and wait.isdigit() else 2 ** n)


def mjcf_dependencies(mjcf_path: Path) -> list[str]:
    """Files an MJCF needs, relative to its own directory: included
    MJCF files (followed recursively) and every <mesh>/<texture>/<hfield>
    file, resolved against <compiler meshdir/texturedir/assetdir>.
    Read from the file itself, so the list is never typed by hand."""
    base = mjcf_path.parent
    seen: list[str] = []

    def walk(rel: str) -> None:
        if rel in seen:
            return
        seen.append(rel)
        root = ET.parse(base / rel).getroot()
        comp = root.find("compiler")
        assetdir = comp.get("assetdir", "") if comp is not None else ""
        meshdir = (comp.get("meshdir", assetdir) if comp is not None else "")
        texdir = (comp.get("texturedir", assetdir) if comp is not None else "")
        for inc in root.iter("include"):
            walk(str(Path(rel).parent / inc.get("file")))
        for tag, d in (("mesh", meshdir), ("hfield", assetdir),
                       ("texture", texdir)):
            for el in root.iter(tag):
                f = el.get("file")
                if f:
                    seen.append(str(Path(rel).parent / d / f))

    walk(mjcf_path.name)
    out: list[str] = []
    for p in seen:
        if p not in out:
            out.append(p)
    return out


def ensure_local(robot: str, root: Path | None = None, *,
                 fetch: bool = True) -> dict[str, Path]:
    """Make every pinned file of ``robot`` present and hash-verified.

    Returns {source key: local path of that source's entry file}. With
    ``fetch=False`` nothing is downloaded and a missing file raises."""
    man = load_manifest(robot)
    entries: dict[str, Path] = {}
    for key, src in man["sources"].items():
        sdir = source_dir(src, root)
        for rel, meta in src["files"].items():
            local = sdir / rel
            if not local.is_file():
                if not fetch:
                    raise ModelSourceError(
                        f"{robot}/{key}: {rel} not in the cache ({sdir}); "
                        "run `robotforge fetch-models` first")
                download(raw_url(src, rel), local)
            got = sha256_file(local)
            if got != meta["sha256"]:
                raise ModelSourceError(
                    f"{robot}/{key}: {rel} sha256 {got} does not match the "
                    f"pinned {meta['sha256']} — refusing to use it")
        entries[key] = sdir / src["entry"]
    return entries


def cached_entries(robot: str, root: Path | None = None) -> dict[str, Path] | None:
    """The verified local entry files if everything is already cached,
    else None (never downloads)."""
    try:
        return ensure_local(robot, root, fetch=False)
    except ModelSourceError:
        return None
