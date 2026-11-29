"""Pinned official model files: the manifest is complete and self-consistent."""
import re

import pytest

from robotforge import model_sources as ms

HEX64 = re.compile(r"^[0-9a-f]{64}$")


def test_g1_manifest_records_repo_commit_licence_for_each_source():
    man = ms.load_manifest("unitree-g1")
    assert set(man["sources"]) == {"mjcf", "urdf"}
    assert man["sources"]["mjcf"]["repo"].endswith("google-deepmind/mujoco_menagerie")
    assert man["sources"]["urdf"]["repo"].endswith("unitreerobotics/unitree_ros")
    for src in man["sources"].values():
        assert re.fullmatch(r"[0-9a-f]{40}", src["commit"])
        lic = src["licence"]
        assert lic["spdx"] == "BSD-3-Clause"
        assert HEX64.match(lic["sha256"]) and lic["file"] in src["files"]
        assert src["entry"] in src["files"]
        for rel, meta in src["files"].items():
            assert HEX64.match(meta["sha256"]), rel
            assert meta["bytes"] > 0


def test_raw_url_and_cache_dir_are_pinned_to_the_commit(tmp_path):
    src = ms.load_manifest("unitree-g1")["sources"]["mjcf"]
    url = ms.raw_url(src, "unitree_g1/g1.xml")
    assert url == ("https://raw.githubusercontent.com/google-deepmind/"
                   f"mujoco_menagerie/{src['commit']}/unitree_g1/g1.xml")
    assert ms.source_dir(src, tmp_path).name.endswith("@" + src["commit"])


def test_missing_file_without_fetch_raises(tmp_path):
    with pytest.raises(ms.ModelSourceError, match="fetch-models"):
        ms.ensure_local("unitree-g1", tmp_path, fetch=False)
    assert ms.cached_entries("unitree-g1", tmp_path) is None


def test_hash_mismatch_is_refused(tmp_path, monkeypatch):
    good = b"<robot/>"
    src = {"repo": "https://github.com/o/r", "commit": "c" * 40,
           "entry": "r.urdf",
           "files": {"r.urdf": {"sha256": ms.hashlib.sha256(good).hexdigest()}}}
    monkeypatch.setattr(ms, "load_manifest", lambda robot: {"sources": {"urdf": src}})
    local = ms.source_dir(src, tmp_path) / "r.urdf"
    local.parent.mkdir(parents=True)
    local.write_bytes(good)
    assert ms.ensure_local("x", tmp_path, fetch=False) == {"urdf": local}
    local.write_bytes(b"<robot>tampered</robot>")
    with pytest.raises(ms.ModelSourceError, match="refusing"):
        ms.ensure_local("x", tmp_path, fetch=False)


def test_mjcf_dependencies_follow_includes_and_meshdir(tmp_path):
    (tmp_path / "scene.xml").write_text(
        '<mujoco><include file="robot.xml"/>'
        '<asset><texture name="t" file="sky.png" type="skybox"/></asset></mujoco>')
    (tmp_path / "robot.xml").write_text(
        '<mujoco><compiler meshdir="assets"/>'
        '<asset><mesh file="a.STL"/><mesh file="b.STL"/></asset></mujoco>')
    deps = ms.mjcf_dependencies(tmp_path / "scene.xml")
    assert deps[:2] == ["scene.xml", "robot.xml"]
    assert "assets/a.STL" in deps and "assets/b.STL" in deps
    assert "sky.png" in deps


def test_manifest_mesh_list_matches_the_mjcf_when_cached():
    entries = ms.cached_entries("unitree-g1")
    if entries is None:
        pytest.skip("G1 model files not cached (robotforge fetch-models)")
    src = ms.load_manifest("unitree-g1")["sources"]["mjcf"]
    deps = {"unitree_g1/" + p for p in ms.mjcf_dependencies(entries["mjcf"])}
    assert deps | {"unitree_g1/LICENSE"} == set(src["files"])


def test_cli_model_commands_fail_cleanly_without_cache(tmp_path, capsys):
    from robotforge.cli import main
    assert main(["model-check", "--cache", str(tmp_path)]) == 2
    assert main(["mujoco-gate", "--cache", str(tmp_path)]) == 2
    assert "fetch-models" in capsys.readouterr().err
