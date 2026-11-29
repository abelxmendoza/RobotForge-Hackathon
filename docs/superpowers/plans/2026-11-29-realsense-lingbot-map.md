# RealSense and LingBot-Map Implementation Plan

> Implement and verify each task in order. The recorded walkthrough is the first release milestone. Live capture preview is a follow-up gated by a hardware benchmark.

This capture workflow supplies the room asset for the [Darkstar Robotics project plan](2026-11-29-darkstar-robotics.md).

**Goal.** Record one room walkthrough with a RealSense attached to a Jetson, reconstruct your living room, and open the environment twin in RealmForge XR on desktop and in VR.

**Architecture.** Run capture on the Jetson and replay the same recording through the existing RGB-D reconstruction and a separate LingBot-Map worker. Export shareable files locally. Keep the reconstruction worker outside the web apps and make placement and navigation in RealmForge explicit.

**Technology.** librealsense, Open3D, LingBot-Map with PyTorch/CUDA, PLY, glTF/GLB, RobotForge’s scan import, and RealmForge XR’s Three.js/WebXR asset loader.

## Scope and acceptance

- First delivery uses a recorded RealSense RGB-D walkthrough of your living room, a loop back to the starting point, and at least three measured distances distributed across the room. Keep all three measurements independent of scale fitting.
- The Jetson is the capture device. Run LingBot-Map on a compatible CUDA workstation if the Jetson cannot run the pinned stack within memory. The current [perception stack](https://github.com/abelxmendoza/Jetson-RealSense-Perception) documents an Orin Nano and D455. Record the actual RAM and JetPack/CUDA versions with the run.
- RealmForge receives a decimated room GLB as a visual layer, with editable floor, walls and obstacles. A dedicated close-range capture is planned separately for Omega1’s visual model.
- Initial acceptance targets are ±5% on the three held-out room distances, a return-pose translation error below 25 cm after a roughly 10 m loop, and a Quest GLB below 50,000 triangles and 10 MiB with textures at most 2048 px per edge. These are proposed pilot targets. Log actual errors and mark any missed target in the run report.
- Keep the recording, model weights and generated scan assets outside source control. Pin the tested LingBot-Map commit and identify the checkpoint by SHA-256.

## 1. Establish the RealSense baseline

Reuse the existing D455 depth characterization and tape-measure sheet. The hardware project already plans an RTAB-Map versus LingBot-Map comparison using the same capture and held-out measurements. Keep that comparison and report the existing Open3D replay as an additional baseline. Record which upstream LingBot-Map release features were exercised.

**RobotForge files.** Reuse `tools/realsense_scan.py` and its existing tests. Add `tools/lingbot_map/export_recording.py` and `tests/test_lingbot_recording.py` for the replay handoff.

- [ ] Record a 30–60 second RGB-D walk in librealsense as `walkthrough.bag`. Include three measured spans, the main doorway and the furniture boundaries in view. Log the measured distances, camera settings and the start and end camera poses or mark them physically for the loop check.
- [ ] Replay with `python3 tools/realsense_scan.py --bag walkthrough.bag --seconds 75 --out baseline.glb`. Choose and log a suitable near/far range for the room using the CLI’s metre-based crop flags. Record duration, frames used, tracking loss and the same three distance errors that will be reported for LingBot-Map.
- [ ] Add `export_recording(bag: Path, output: Path, sample_hz: float) -> Path`. Export ordered RGB PNGs, aligned depth in metres, source timestamps and color camera intrinsics. Preserve the first eligible frames during playback for reconstruction and record any dropped or unmatched frames. Return the capture manifest path. Start at 5 Hz for the pilot. For a ROS 2 bag, use a ROS-aware replay exporter that produces the same capture manifest, including relevant transforms. The librealsense replay command above consumes a librealsense recording.
- [ ] Verify representative timestamped pairs against one real replay. In `pytest -q tests/test_lingbot_recording.py tests/test_realsense_scan.py`, assert the exporter preserves ordering and intrinsics with variable input cadence, rejects missing color/depth streams with an actionable message, and leaves no completed manifest for a partial export.

## 2. Reconstruct, calibrate and package

**RobotForge files.** Add `tools/lingbot_map/reconstruct.py`, `tools/lingbot_map/package_map.py`, and `tests/test_lingbot_map_package.py`. Keep model dependencies in a dedicated environment.

- [ ] Smoke-test upstream inference on the exported image sequence using the upstream image-folder path. Record the checkpoint hash, commit, input resolution, effective frame rate, attention backend, peak memory and wall time. Start with native PyTorch SDPA for compatibility. Benchmark FlashInfer only on a supported configuration.
- [ ] Add `reconstruct(capture_manifest: Path, checkpoint: Path, output: Path) -> Path`. Use the pinned upstream inference and postprocessing API to emit color, confidence, predicted depth and camera poses with original frame IDs. Store the exact pixel transform used for resize/crop. Keep export independent of the interactive demo viewer.
- [ ] Add `package_map(reconstruction_manifest: Path, capture_manifest: Path, output: Path) -> Path`. Align predicted depth samples with valid RealSense observations in the same camera frame and pixel coordinates, then fit and log one robust positive metric scale. Scale the cloud and camera translations consistently. Orient the floor manually using three confirmed points for this pilot. Verify handedness and write Y-up, metre-based outputs. Insufficient or inconsistent matched depth produces a calibration failure with diagnostics.
- [ ] Emit `map.json` with `schemaVersion: 1`, capture ID, `units: "m"`, `upAxis: "Y"`, `scaleStatus` (`"verified"` or `"unverified"`), scale fit statistics, held-out distance errors when measured, and relative paths to `room.glb` and `trajectory.json`. The trajectory contains source frame IDs, timestamps in milliseconds, and world-space camera positions in metres. Write raw diagnostics separately.
- [ ] Mesh the room from filtered geometry, simplify for Quest, and retain the aligned source geometry for future edits. In `pytest -q tests/test_lingbot_map_package.py`, assert a synthetic scaled scene retains measured distances after conversion, rejects invalid depth, preserves a right-handed frame, and reports unverified scale when held-out checks are missing or exceed the target. On the real walkthrough, compare both pipelines using the same measured spans and report loop error, visible holes and tracking failures.

## 3. Open the living-room twin in RealmForge

- [ ] **RealmForge XR.** Open **Build → Property scans → Add scans (.glb)** and import the calibrated room. Check measured scale without applying a second correction if the import already matches. Align the floor and add editable walls, furniture and doorway clearances for routing. Save and export a local `.rfproperty` bundle for the Quest so the mesh travels with the project. Reopen it and verify transforms, scale and the scene’s editable obstacles.
- [ ] Run RealmForge’s `npm test` and `npm run build`. On desktop and Quest, open the same scene, verify room scale at 1:1, and send a virtual robot around an added wall. Remove the wall and check that the route updates. This confirms the visual import and the editable collision layout work together.
- [ ] Record the capture, scale report, file budgets and desktop and Quest results as one pilot run. If the existing RealmForge asset workflow is sufficient, use it for the pilot. Keep automatic capture handoff and the shared simulation scenario as subsequent integration work.

## 4. Decide whether to stream live

- [ ] Benchmark the pinned stack on the actual Jetson for five minutes with the live camera attached. Log inference rate, capture-to-preview latency, queue drops, peak memory and thermal throttling. Use a pilot gate of at least 5 processed FPS, median preview latency under 1 second, and no out-of-memory or sustained thermal collapse.
- [ ] If the Jetson passes, prototype a LAN-only preview of decimated points and trajectory updates. If the Jetson misses the gate, benchmark capture on the Jetson with inference on a nearby workstation. Keep a bounded queue and show a clear disconnected state. Verify recovery after unplug/reconnect and confirm the saved full-resolution capture remains replayable.
- [ ] Consider live rendering in RealmForge only after the recorded scene works on Quest. Keep navigation geometry editable and user-approved.

## Sources

- [LingBot-Map upstream and performance notes](https://github.com/robbyant/lingbot-map)
- [RobotForge RealSense scanner](../../../tools/realsense_scan.py)
- [RealmForge XR Property scans](https://github.com/abelxmendoza/RealmForge-XR#scanning-with-scaniverse)
