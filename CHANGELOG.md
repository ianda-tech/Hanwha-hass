# Changelog

All notable changes to this integration are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project uses [semantic versions](CONTRIBUTING.md).
The newest entry is the version in `custom_components/hanwha_vision/manifest.json`.

## [2.1.2] - 2026-12-15

### Fixed

- Camera entities add on Home Assistant 2026.12. A camera is linked to the Wave server with `via_device_id` after that device is registered. The deprecated `via_device` tuple was rejected while the server device was still missing, so the camera was never added.
- The Wave event poll is a config-entry background task. Startup no longer waits for `WaveServer._poll_events`.
- The unverified TLS context for a Wave server is built off the event loop.

## [2.1.1] - 2026-12-15

### Fixed

- Camera entities add again when a Wave camera's address is an RTSP stream. Home Assistant only accepts an http or https link on the device, and that stream address was rejected before the entity id existed. The stream URL is unchanged. The device link is the camera's web page, or the Wave server's web page when the camera has no http(s) address.
- The Wave event poll is a background task, so startup no longer waits for it to finish.

## [2.1.0] - 2026-12-15

### Added

- A discovered camera is labelled with its model and address, for example `Hanwha Vision PNM-9085RQZ (192.168.1.50)`. A discovered Wave server is labelled `Wave server (192.168.1.10)`. The same text is shown on the confirm step. The model is read without a password when the camera allows it, and filled in from device info after sign-in. Zeroconf discovery is included alongside DHCP.

## [2.0.0] - 2026-12-15

First tagged release. A Wisenet Wave server can be added, and each camera it lists becomes a Home Assistant device.

### Added

- A Wisenet Wave connection. The integration signs in to the mediaserver, usually HTTPS port 7001, and creates a device per camera. Video is the server's RTSP stream.
- Camera names come from the Wave server, and the server device uses the Wave system name. A rename in Wave shows up on the next refresh unless the device was renamed in Home Assistant.
- Two Wave resources that share an IP stay separate devices. Their ids are the Wave resource ids.
- A directly added camera is removed when the server lists that one resource, and its entity ids move with it. When several resources share the address, the direct entry is disabled instead.
- DHCP discovery skips a camera a configured Wave server already lists.
- When a camera is reachable, it keeps the SUNAPI event sensors and the two-way image and stream settings. Otherwise motion and analytics come from the Wave event log, and two-way settings use the advanced parameters Wave returns.
- This changelog, the versioning rules, and a release workflow that tags `vX.Y.Z` and publishes a GitHub release when the manifest version changes on `main`.
- Official Hanwha Vision icon and logo files for Home Assistant and HACS.

### Fixed

- Day/night mode translations use the lowercase state keys `auto`, `color`, and `bw`, which hassfest accepts. The camera still receives `Auto`, `Color`, and `BW`.
- Entity ids for a Wave camera are the Wave resource id plus the entity key, so a reload does not create a second copy. Sensors that had been keyed by the camera serial are moved onto that id. Extra SUNAPI channels on a single Wave resource are not turned into more entities. A detection id that changes every event does not create a new sensor.

## Earlier development

These manifest versions were not tagged. Version 2.0.0 replaces 0.3.0.

- **0.1.0** (2026-11-09). Read-only SUNAPI client with Digest authentication, an HTTP 490 lockout stop, RTSP streams, snapshots, and event binary sensors.
- **0.1.1** (2026-11-09). WiseAI person, line crossing, loitering, and tailgating names from a live XNO-A9084R walk.
- **0.2.0** (2026-11-09). Optional image and stream controls, off unless **Allow configuration changes** is on.
- **0.2.1** (2026-11-09). Human rule names, detection auto-off, and controls when a CGI 2.6 camera returns an empty attribute list.
- **0.2.2** (2026-11-09). The attributes response in diagnostics, and a built-in WiseNet range list when the camera does not describe its own.
- **0.2.3** (2026-11-09). A name for every control, including WDR level. The WiseAI sensor follows its child detections.
- **0.2.4** (2026-11-09). A codec change is read back for up to 10 seconds before it is reported as rejected.
- **0.3.0** (2026-12-14). The Wave server support that 2.0.0 now releases.
