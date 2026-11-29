"""Pin the Unitree G1's official model files: Menagerie MJCF + unitree_ros URDF.

Writes catalog/models/unitree-g1.json: for each source, the repository,
the exact commit, the licence (its LICENSE file is hashed as evidence and
its opening lines quoted), the entry file, and the sha256 of every file
the model needs. The MJCF's mesh list is read from the MJCF itself.

Which URDF: Menagerie's unitree_g1 README says its g1.xml was "derived
from the publicly available MJCF description ... g1_29dof_rev_1_0.xml" in
unitree_ros. The URDF with the same name, g1_29dof_rev_1_0.urdf, is the
like-for-like counterpart, so that is the one pinned here. (The Robodex
entry's older mass figure came from g1_29dof.urdf, a different revision;
the model check reports against rev_1_0.)

    python tools/import_g1_mujoco.py            # the commits below
    python tools/import_g1_mujoco.py --menagerie-commit <sha> --unitree-ros-commit <sha>

Downloads go to the model cache (see robotforge.model_sources); only the
manifest is written into the repository.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from robotforge import model_sources as ms  # noqa: E402

# Resolved with `git ls-remote <repo> HEAD` on 2026-11-29.
MENAGERIE_COMMIT = "79a68d43c43bf2a2b281495be4c0fe7759506db2"
UNITREE_ROS_COMMIT = "ed3803887b2690d445b534084df0c50d7507d76a"


def _fetch(src: dict, rel: str, root: Path) -> Path:
    local = ms.source_dir(src, root) / rel
    if not local.is_file():
        ms.download(ms.raw_url(src, rel), local)
    return local


def _licence(src: dict, rel: str, root: Path, spdx: str) -> dict:
    path = _fetch(src, rel, root)
    head = [ln.strip() for ln in path.read_text(errors="replace").splitlines()
            if ln.strip() and not set(ln.strip()) <= {"="}][:3]
    return {"spdx": spdx, "file": rel, "sha256": ms.sha256_file(path),
            "evidence": " / ".join(head)}


def build(menagerie_commit: str, unitree_ros_commit: str, root: Path) -> dict:
    men = {"repo": "https://github.com/google-deepmind/mujoco_menagerie",
           "commit": menagerie_commit, "format": "MJCF",
           "entry": "unitree_g1/scene.xml", "model_file": "unitree_g1/g1.xml"}
    ros = {"repo": "https://github.com/unitreerobotics/unitree_ros",
           "commit": unitree_ros_commit, "format": "URDF",
           "entry": "robots/g1_description/g1_29dof_rev_1_0.urdf"}

    scene = _fetch(men, men["entry"], root)
    _fetch(men, men["model_file"], root)
    rels = ["unitree_g1/" + p for p in ms.mjcf_dependencies(scene)]
    men["licence"] = _licence(men, "unitree_g1/LICENSE", root, "BSD-3-Clause")
    rels.append("unitree_g1/LICENSE")
    men["files"] = {}
    for rel in rels:
        p = _fetch(men, rel, root)
        men["files"][rel] = {"sha256": ms.sha256_file(p), "bytes": p.stat().st_size}

    ros["licence"] = _licence(ros, "LICENSE", root, "BSD-3-Clause")
    ros["files"] = {}
    for rel in (ros["entry"], "LICENSE"):
        p = _fetch(ros, rel, root)
        ros["files"][rel] = {"sha256": ms.sha256_file(p), "bytes": p.stat().st_size}

    return {
        "robot": "Unitree G1",
        "robodex": "#009",
        "retrieved": dt.date.today().isoformat(),
        "note": ("Pinned by tools/import_g1_mujoco.py from the upstream files "
                 "themselves. Menagerie's unitree_g1/g1.xml is derived from "
                 "unitree_ros g1_29dof_rev_1_0.xml (its README); the URDF of the "
                 "same revision is the comparison counterpart. Meshes are not "
                 "committed: `robotforge fetch-models unitree-g1` downloads them "
                 "into the model cache and checks every sha256."),
        "sources": {"mjcf": men, "urdf": ros},
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--menagerie-commit", default=MENAGERIE_COMMIT)
    ap.add_argument("--unitree-ros-commit", default=UNITREE_ROS_COMMIT)
    ap.add_argument("--cache", type=Path, default=None)
    a = ap.parse_args(argv)
    man = build(a.menagerie_commit, a.unitree_ros_commit, a.cache or ms.cache_dir())
    out = ms.manifest_path("unitree-g1")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(man, indent=1, sort_keys=False) + "\n")
    n = sum(len(s["files"]) for s in man["sources"].values())
    print(f"wrote {out.relative_to(REPO)} ({n} pinned files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
