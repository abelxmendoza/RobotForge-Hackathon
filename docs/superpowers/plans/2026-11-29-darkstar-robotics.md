# Darkstar Robotics Implementation Plan

**Goal.** Build a digital twin of your living room in RealmForge XR first. Then build a realistic, physically simulated Omega1 in RobotForge and bring it into the living room on desktop and in VR.

## Product roles

| Tool | Owns | Publishes to the project |
| --- | --- | --- |
| Darkstar Robotics | Project home and development workspace | Project links, tool and resource directory, pinned versions and simulation results |
| RealmForge XR | Environment capture import, scene authoring and XR navigation preview | Room visuals, editable collision geometry, spawn and goal poses |
| RobotForge | Robot design, Robodex selection, engineering checks and physics simulation | Versioned robot spec, visual model, physics assets when available and run evidence |
| RealSense + Jetson + LingBot-Map | Capture and reconstruction | Calibrated room assets and provenance via the [capture plan](2026-11-29-realsense-lingbot-map.md) |

The existing [Darkstar Robotics macOS workstation](https://github.com/abelxmendoza/HangarBay) can add a lightweight project home with links to the two apps, project files, documentation, repositories and hardware resources. Prove one workflow across the existing apps before choosing a shared sign-in, hosted asset storage or a repository migration.

## Portable project

Use a versioned scenario manifest as the handoff. The first version records the following.

- Project and scenario IDs, schema version, and pinned world and robot revisions.
- World visuals and explicitly authored collision geometry. A scan mesh is the visual layer. The pilot collision layer consists of a floor and editable wall or obstacle boxes.
- Robot visual, footprint and drive type, with a physics model and controller reference where available. Record whether the robot is a project design or derived from a Robodex entry. Declare navigation and physics support independently.
- Units in metres, a right-handed Y-up frame, and spawn and goal poses. Convert that frame at the simulator boundary, including heading, goal, obstacles and the robot’s height reference.
- Results keyed to scenario revision with engine name and version, robot and world revisions, outcome and engine-specific evidence. This lets someone rerun the original scenario even after editing the world or robot.

Start with a local package and reference IDs. Reject missing required files and unsupported schema versions with a clear explanation. Keep capture provenance and scale status attached to scanned worlds.

## Build order

1. **Capture and open the living room in RealmForge.** Use the linked RealSense and Jetson capture plan. Import the calibrated room through Property scans as a visual layer, align the floor, and create editable walls, doorway clearances, furniture and obstacles. Save the world independently of any robot. Verify that the same revision reopens at the expected scale on desktop and in Quest VR. Keep the original recording and scan local by default. A synthetic room can test import code while capture is pending.
2. **Build Omega1 in RobotForge.** Start from the existing Omega1 project and its evidence. Capture a dedicated close-range walkaround for appearance. Confirm chassis and wheel dimensions, axle placement, mass and mass distribution where measurable, plus motors and sensors actually fitted. Map each driven joint, contact surface, actuator limit and onboard sensor to a simulation model. Keep measured, manufacturer-specified and estimated values distinguishable when editing the robot. Allow RobotForge to launch the physics run for the saved robot revision.
3. **Validate Omega1 physics.** Compare low-speed straight drive, left and right turns, stopping distance and clearance against repeatable physical runs when Omega1 is available. Track wheel slip, drift and collision response in the model. Run the same drive checks after changing a part or parameter. Evaluate sensor simulation against the intended scenario and record which sensors and behaviors have been validated. Agree numerical tolerances from real runs and measurement repeatability before marking the model validated.
4. **Place and simulate Omega1 in RealmForge.** Import the exact RobotForge revision, including visual and footprint. Use the same room, robot, spawn and goal in desktop and VR. Run RealmForge’s navigation preview and verify rerouting when furniture moves. Launch a physics run against the exported room collision geometry through the RobotForge simulation backend, with results linked to the same saved scenario. Exercise coordinate conversion using an asymmetric fixture so a mirrored room or wrong heading is apparent.
5. **Extend the RobotForge workflow to more robots.** Support editing, designing, importing from Robodex, and launching simulations from a saved version. Document model and controller requirements by robot type. Start with another ground robot, then verify humanoid joints, balance and ground contact, and drone thrust, flight control and three-dimensional collision geometry. RealmForge imports each robot with the capabilities declared by its RobotForge revision.
6. **Add the Darkstar home.** Expose the world, robot, capture tools and run results from one project page. Keep the versioned handoff usable directly from both apps while the home is being built.

## First milestone and first combined demo

The first milestone is your measured living room saved in RealmForge, usable for world editing and walkthroughs on desktop and in VR. Check three independently measured spans, placement of the floor and major obstacles, and the ability to reopen the scene.

The first combined demo is Omega1 in that room. Use a start and goal visible from both desktop and VR, then run the same setup with the physics-backed Omega1 model. Save the room and robot revisions with the route preview and the physics result.

A Robodex entry with only visual data remains usable for placement. Running it in physics requires a supported model and controller.

## Existing entry points

- [RobotForge foundation and model validation](https://github.com/abelxmendoza/RobotForge)
- [Darkstar Robotics macOS workstation](https://github.com/abelxmendoza/HangarBay)
- [RobotForge engineering, Robodex and Gazebo workflows](https://github.com/abelxmendoza/RobotForge-Hackathon)
- [RealmForge XR editor and route preview](https://github.com/abelxmendoza/RealmForge-XR)
