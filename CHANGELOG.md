# Changelog

All notable changes to this integration are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project uses [semantic versions](CONTRIBUTING.md).
The newest entry is the version in `custom_components/hanwha_vision/manifest.json`.

## [2.3.3] - 2026-12-15

### Fixed

- The Hanwha cameras sidebar is a panel in the Home Assistant page. It loads the camera list over the signed-in websocket. The camera web page is opened with a short-lived admin cookie, because an iframe cannot send the bearer token and was answering 401. Camera passwords are not in that page.
- The secondary camera, its settings, and the secondary resolution sensor use the profile number in the RTSP URL that camera plays. The sensor shows that profile's configured resolution.
- A clock repair asks for an NTP server and sets it only after you submit. The suggested server is the Home Assistant host's gateway, or au.pool.ntp.org. The time zone is Home Assistant's. A camera with no SUNAPI account gets instructions instead. Sync time uses the same NTP server. The Wave server address is not used as an NTP server.
- Reconfigure leaves Password and Camera password optional, and a blank value keeps the stored one. Connection, Camera username and Camera password have labels. The connection starts as the one the entry already uses. Choosing Camera or NVR for a Wave address says so, instead of an unexpected camera response.

## [2.3.2] - 2026-12-15

### Fixed

- Primary and secondary settings follow the profile number in the RTSP URL Wave reports for that stream. NX lists those URLs as stream 1 and stream 2. Stream 1 was being read as the secondary, so a 480x480 secondary was edited through the primary profile. When the secondary URL has no profile number, those settings are left unbound instead of copying the primary profile. The camera's default profile is used for primary only when Wave does not name one. Entity ids are unchanged.
- The event poll and the camera event stream are started with Home Assistant's started helper, on the event loop. After 2.3.1 they could stay stopped, so the event stream stayed disconnected and clock drift and the last event stayed unknown.

## [2.3.1] - 2026-12-15

### Fixed

- Home Assistant startup no longer waits on `WaveServer._poll_events` or the camera event stream. Those loops start after Home Assistant is running, still as config-entry background tasks.
- New entities use a short name without "Any", and an entity id of `<camera>_<thing>` with the leading camera number and a `front_yard_` or `alfresco_` zone prefix removed. The device name keeps the number, for example `5. Garage Entry Motion` and `binary_sensor.garage_entry_motion`. Existing registry entries keep their unique ids and any id or name already set.

## [2.3.0] - 2026-12-15

### Added

- A Lovelace card, **Hanwha fisheye**, for fisheye models (XNF, PNF, QNF, SNF, TNF). Zoomed out it shows the raw circle. Zooming in dewarps that circle into a perspective view, and zooming out returns to the circle. Drag pans with a little inertia, and a double tap resets the view. Single, quad, panorama and double panorama are layouts of the one live picture. Ceiling, wall and ground come from the camera when it reports a mount, and the card can override them. The card is registered as a Lovelace resource when Home Assistant is using storage mode.

## [2.2.0] - 2026-12-15

### Added

- Recordings in the Media panel under Hanwha Vision: server or standalone camera, then camera, date, and clip. Each clip shows the time and duration and plays in the browser.
- Wave footage, bookmarks, and analytics events, played from the server's MP4 endpoint. The session token stays on the request and is not written to the log.
- SUNAPI timeline search for a camera or NVR that is not behind a configured Wave server, with ffmpeg remuxing the RTSP playback.
- An **Export recording clip** action that saves an MP4 into the Home Assistant media folder.
- A `recording` attribute on the last-event sensor.
- Zone and line names from the camera configuration and from Wave analytics. A line called Gate Line on the Driveway camera is `Driveway Line Crossing - Gate Line`. An unnamed line stays `Line 1`. The entity id does not change when the name does.
- An administrator sidebar, **Hanwha cameras**, and a device link that open each camera or Wave server web page through Home Assistant. The camera password stays on the server.
- Last-event times that a camera reports before 2020, or more than five minutes from Home Assistant, are replaced with the time the event arrived. A Clock drift sensor and a Camera clock out of sync problem show the gap, and a repair is raised. Sync time sets that camera's clock from Home Assistant and turns on NTP. It is hidden when the camera has no SUNAPI account, and it does not change the Wave server clock.
- WiseAI status is Running, Stopped, Not installed, or Built-in. The old WiseAI sensor was a detection summary with a running device class, so a quiet scene read as Not running. An installed app named WiseAI whose status is `Running...`, as on the PND-A9082RV, is Running. Built-in is only when no WiseAI app is listed and the firmware still has it, as on the XNF-A9014R. A stopped Open SDK app gets a Start WiseAI button.
- Primary and secondary streams follow the recorder's own primary and secondary profile when the camera is on Wave. The profile number is read from the stream URL. On the PND-A9082RV that is profile 2 for primary (H.264) and profile 1 for secondary (MJPEG), and that order is kept even though both pictures are 3840x2160. A direct camera still uses picture size: the largest is primary and the smallest H.264 is secondary. Codec, resolution, frame rate, bitrate, GOP and bitrate-control entities use that same profile. Visible names are Primary codec, Primary resolution, and so on. Entity ids such as `_ch0_main` stay the same when the profile number changes. A repair is raised when the secondary stream is not a lower resolution than the primary. Diagnostic sensors show Primary resolution and Secondary resolution.
- Sub streams play again. On a direct camera the low stream is the H.264 profile from `videoprofile`, at `profileN/media.smp`, with the sensor number in the path on a multi-channel camera such as the XNF-A9014R. On a Wave camera that answers SUNAPI, that same profile is used with the camera's own account. A camera that only exists in Wave uses `rtsp://server:7001/{id}?stream=1` and the Wave session token, which is sent as a header and is not written into the URL. Entity ids are unchanged.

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
