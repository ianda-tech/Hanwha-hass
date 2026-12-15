<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="custom_components/hanwha_vision/brand/dark_logo.png">
    <img alt="Hanwha Vision" src="custom_components/hanwha_vision/brand/logo.png" width="520">
  </picture>
</p>

<h1 align="center">Hanwha Vision for Home Assistant</h1>

<p align="center">
  A custom integration for Hanwha Vision (Wisenet) cameras, NVRs, and Wisenet Wave servers.
</p>

<p align="center">
  <a href="https://github.com/hacs/integration"><img alt="HACS custom integration" src="https://img.shields.io/badge/HACS-Custom-41BDF5.svg"></a>
  <a href="https://github.com/ianda-tech/Hanwha-hass/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/ianda-tech/Hanwha-hass?display_name=tag&label=version"></a>
  <a href="https://www.home-assistant.io/"><img alt="Minimum Home Assistant 2025.1.0" src="https://img.shields.io/badge/Home%20Assistant-2025.1.0-41BDF5"></a>
  <a href="https://github.com/ianda-tech/Hanwha-hass/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/ianda-tech/Hanwha-hass/actions/workflows/ci.yml/badge.svg"></a>
</p>

The domain is `hanwha_vision`. A camera or NVR is reached with [SUNAPI](https://step.hanwhavision.com/) (`/stw-cgi`) and HTTP Digest. A Wisenet Wave server is reached with its REST API, and each camera it lists becomes a Home Assistant device.

A wrong password is sent through the Digest handshake once. **HTTP 490 (account blocked) stops every further sign-in attempt** and asks Home Assistant to reauthenticate. The integration will not keep trying.

| | |
| --- | --- |
| Version | [Latest release](https://github.com/ianda-tech/Hanwha-hass/releases) |
| Versions | [How versions and tags work](CONTRIBUTING.md) |
| Home Assistant | 2025.1.0 or newer |
| Install | [HACS](#install-with-hacs) or [manual](#manual-install) |
| Licence | [MIT](LICENSE) |

## Features

| | Direct camera or NVR | Camera reached through Wave | Camera listed by Wave but not reachable |
| --- | --- | --- | --- |
| Live view | RTSP from the camera | RTSP from the Wave server | RTSP from the Wave server |
| Snapshot | `video.cgi` | SUNAPI snapshot when the camera answers | Wave thumbnail |
| Motion, tamper, WiseAI events | SUNAPI `monitordiff` | SUNAPI `monitordiff` | Wave event log |
| Image and stream settings | When **Allow configuration changes** is on | Same, with the camera's SUNAPI account | Wave advanced parameters only |
| Alarm input and output state | Yes. Nothing is switched | Yes, when SUNAPI answers | No |
| Recordings in Media | SUNAPI timeline, played through ffmpeg | Wave footage and events, played as MP4 from the server | Same as a reached camera when the server has footage |

## What it looks like

These pictures are illustrations of the setup form, the device page, a camera card, and a Wave server. They are not screenshots from a running Home Assistant, and they are not photographs from a camera.

<p align="center">
  <img alt="Illustration of the Hanwha Vision config flow set to a Wisenet Wave server" src="docs/images/config-flow.jpg" width="720">
</p>

<p align="center">
  <img alt="Illustration of entities for a front gate camera, including Any person and day/night mode" src="docs/images/entities.jpg" width="720">
</p>

<p align="center">
  <img alt="Illustration of a Front gate camera card" src="docs/images/camera-view.jpg" width="720">
</p>

<p align="center">
  <img alt="Illustration of a Wisenet Wave server sending Front gate, Driveway, and Lobby into Home Assistant" src="docs/images/wave.jpg" width="720">
</p>

## Recordings

Open **Media → Hanwha Vision**. A Wave server is listed by its server name, then each camera by the name stored on Wave, then a date, then the clips. A camera added on its own skips the server level and starts at its dates. A camera that belongs to a configured Wave server is not listed a second time.

<p align="center">
  <img alt="Illustration of the Media panel showing Hanwha Vision recordings for one camera on one day" src="docs/images/recordings.jpg" width="720">
</p>

Each clip shows the time, the kind (recording, motion, person, line crossing, and so on), and the duration. Choosing one plays it in the browser. Wave clips are the server's MP4, requested with the session token in the header and proxied by Home Assistant so the token is not in the page address. A direct camera or NVR is searched with `recording.cgi?msubmenu=timeline`. Playback is the camera's RTSP recording URL, remuxed by ffmpeg. The browser plays H.264 in that MP4. H.265 from the camera may not play until the camera or the Wave server transcodes it. Clips longer than 15 minutes are refused.

The action **Export recording clip** writes the same MP4 into `media/hanwha_vision/`. The last-event sensor has a `recording` attribute with a media-source link covering a short window around that event.

A line, area, or detection zone uses the name configured on the camera or in Wave. The Driveway camera's line called Gate Line is `Driveway Line Crossing - Gate Line`. A line with no name is `Line 1`. Reloading picks up a renamed zone. The entity id stays on the rule index, so the entity id does not change.

## Camera web pages

Administrators get a **Hanwha cameras** item in the sidebar. It lists each camera and the Wave server. Each device page also has a link, **Visit**, which opens the same place. The address is `/api/hanwha_vision/proxy/<device>/`. Home Assistant signs the camera in with digest authentication, or sends the Wave session token, and rewrites links so they stay on Home Assistant. Only hosts that belong to a configured camera or server are forwarded.

On the XNO-A9084R, XNF-A9014R, XNF-A9014RV, PND-A9082RV and XND-A9084RV, the SUNAPI web pages are ordinary HTML. WiseAI and the other setup forms can be changed through the proxy. The plugin video player on those pages does not play, because it expects to talk to the camera directly. A Dahua camera that Wave is recording is forwarded only when Wave stored an account for it, and pages that require that vendor's plugin or a fixed camera address will not work fully. The Wave server's own web app often asks for its password again in the browser. That password is not filled in by the integration. The recordings browser does not need that login.

This picture is an illustration, not a screenshot.

## Fisheye dewarp

Fisheye models (names starting with XNF, PNF, QNF, SNF or TNF, including the XNF-A9014R) can use the **Hanwha fisheye** Lovelace card. The integration registers it when Lovelace is in storage mode. In YAML mode, add a resource of type module at `/hanwha_vision/hanwha-dewarp-card.js`.

Zoomed fully out, the card shows the raw fisheye circle. The scroll wheel, or a pinch on a phone, zooms in and the picture eases into a normal perspective view. Zooming back out returns to the circle. Drag to look around. A double tap resets the view. Single, quad, panorama and double panorama are layouts of that one picture. Ceiling, wall and ground are read from the camera when it reports a mount, and the card editor can override them.

![Fisheye circle beside the dewarped view](docs/images/fisheye-dewarp.svg)

The projection runs in the browser. It uses the camera's live picture when the stream exposes a video element, and snapshots otherwise. It is not the camera's own dewarp channels, and it needs WebGL.

## Why some cameras have more entities

A camera that Home Assistant can also reach with SUNAPI has the same base sensors as a Wave-only camera, plus the Hanwha rule sensors (a line or area named by the camera), the WiseAI summary, and any alarm inputs and outputs the camera reports. Those are not a second copy of the Wave sensors. The event stream uses SUNAPI when the camera answers, and Wave's log otherwise, not both. The shared set is 43 entities: the event detectors, the main and sub streams, the analytics event, the diagnostic sensors, and the clock sensors. The higher counts on the Hanwha cameras are those extra SUNAPI sensors.

A last-event time of 1 or 2 January 2000 is the clock on that camera. A camera with no NTP starts at 2000-01-01 when it boots and then runs, so the time of day is real and the year is not. The XNF-A9014R that shows an event a few seconds ago has a set clock. When a reported time is before 2020 or more than five minutes from Home Assistant, the sensor uses the arrival time and Camera clock out of sync turns on. **Sync time** is with the diagnostic sensors, next to Clock drift. It sets that camera from Home Assistant and enables NTP. It does not change the Wave server. A camera with no SUNAPI account has no button. If the account Wave stored can read the camera but cannot change settings, a repair asks for a camera admin account in the integration options. That password stays in the config entry.

**WiseAI** is Running, Stopped, Not installed, or Built-in. On the XNF-A9014R, firmware 26.04 and CGI 2.6.8, WiseAI is part of the camera rather than an Open SDK app, so the status is Built-in. The separate WiseAI detection sensor is on only while a person, vehicle, or other detection is on. A stopped Open SDK package gets **Start WiseAI**. Their ids still start with the Wave resource id, so a reload does not add another set.

## Install with HACS

1. In HACS, open **Integrations**, then the menu, then **Custom repositories**.
2. Add `https://github.com/ianda-tech/Hanwha-hass` as category **Integration**.
3. Install **Hanwha Vision** and restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration → Hanwha Vision**.

HACS uses GitHub releases when they exist. The [Release workflow](.github/workflows/release.yml) publishes one after a version change is merged to `main`. Until the first release exists, install from `main`.

### Manual install

Copy `custom_components/hanwha_vision` into `config/custom_components` and restart Home Assistant.

## Configuration

Add the integration and choose the connection.

**Camera or NVR (SUNAPI).** Host, port (`80` for HTTP, `443` for HTTPS), username, and password. Use a **User**-level account when you can create one. Device info, stream URIs, and the event stream are available to that level. Admin-only calls are skipped when the camera refuses them.

**Wisenet Wave server.** See [Wisenet Wave](#wisenet-wave).

HTTPS is recommended. Turn off certificate verification only for a device whose self-signed certificate you accept.

Five bad logins can block the account on the camera (HTTP 490). If that happens:

1. Wait until the camera clears the block. Do not keep submitting the form.
2. Open the reauthentication repair and submit the correct password **once**.

The two cameras are **Primary** and **Secondary**, the same words Wave uses. On a Wave server the primary camera follows Wave's primary stream and the secondary camera follows Wave's secondary stream. If the secondary picture is larger, they are swapped. A camera that is not on Wave uses the largest profile as primary and the smallest H.264 profile as secondary, separately on each sensor. Profile numbers are not assumed. The entity ids still end in `_main` and `_sub`. Diagnostic sensors show Primary resolution and Secondary resolution. The options flow can hide the secondary camera and the model, firmware, CGI, and Open SDK sensors. It also holds **Allow configuration changes** (off for a new install) and **Detection auto-off** (10 seconds). The event stream itself always runs.

DHCP discovery matches the Hanwha OUIs `e4:30:22` and `00:09:18`. Zeroconf is also watched for Hanwha and Wisenet announcements. A discovered camera is shown as `Hanwha Vision PNM-9085RQZ (192.168.1.50)`. A discovered Wave server is shown as `Wave server (192.168.1.10)`. The model is read before sign-in when the camera allows it.

## Wisenet Wave

Choose **Wisenet Wave server**. The host is the Wave server, usually HTTPS port **7001**. The integration signs in, lists every camera, and creates a Home Assistant device for each one.

The config entry and the server device use the name Wave has for the system, for example `DARSO-KSDE-WAVE`, instead of a generic label. Each camera uses the name stored on the server (`1. Front Gate`, `7. Pool Side`, and so on), including cameras whose own hostname is just `Camera`. A rename in Wave is picked up on the next refresh. A name you set in Home Assistant stays.

Two Wave resources can share one IP. `6. Alfresco MASKED` and `6. Alfressco` are that case: one physical device, two resources. Both become cameras. Their ids are the Wave resource ids, not the IP or the MAC, so they are not folded together. Placeholder models such as `IPCAM` or `media.smp` are not shown when Wave or the camera has a real model.

A camera you already added directly is removed when the server lists that one resource, and the entity ids move to the server entry so history stays. If several Wave resources share that camera's address, the direct entry is disabled instead. Its history is not assigned to one of the resources. Cameras the server does not list are unchanged. DHCP discovery does not offer a camera the server already manages.

Video is the server's RTSP stream (`rtsp://<wave>:7001/<camera id>`), so playback goes through Wave. When a camera URL is reachable and a SUNAPI account is available (the credentials Wave stored, or the optional camera username and password), that camera gets the same event sensors and the same two-way image and stream controls as a camera added directly. If the camera is not reachable from Home Assistant, motion and analytics come from the Wave event log, and two-way settings are limited to the advanced parameters Wave itself returns.

## Supported devices

- Hanwha Vision and Wisenet cameras and NVRs that speak SUNAPI over HTTP with Digest authentication.
- A Wisenet Wave mediaserver (the Nx Witness API on port 7001).

Event names were checked against an XNO-A9084R walk on 9 November 2026 (`tests/fixtures/xno_a9084r_walk.json`). Other models use the same SUNAPI names when they send them. NVR channel devices are represented when `DeviceType` says the unit is an NVR. That path is not yet backed by a recording from a real recorder.

The integration can sit next to UniFi Protect and Home Assistant's ONVIF integration. It does not replace either of them.

### Events

On the XNO-A9084R the WiseAI name is `OpenSDK.<App>.<AppEvent>`. The app id is ignored. The first time a rule is seen, an extra binary sensor is added, named like `Line crossing FrontYard`. The aggregate sensor stays as well, named `Any person`, `Any motion`, and so on.

| Sensor | What turns it on |
| --- | --- |
| Person | `Person`, `Human`, `People`, or `Pedestrian`, or an object count above zero |
| Line crossing | `LineCrossing`, or `VideoAnalytics.Passing` |
| Intrusion, enter, exit, appear | `IvaArea` with that action |
| Loitering | An action or name of `Loitering` |
| Tailgating | A name containing `tailgat` |
| Motion | `MotionDetection`, including a WiseAI motion area |

Person, line crossing, loitering, and tailgating are enabled by default. Audio classification, defocus, fog, mask, social distancing, and vehicle sub-types are created disabled. Names that still do not match are published on the Home Assistant event `hanwha_vision_event`.

Person, face, plate, and vehicle detections turn off about 10 seconds after the last report, because the camera often sends only `state: true`. Motion, line crossing, and intrusion follow the clear the camera sends. Plate text and face images are not stored.

## Configuration changes

Image and stream changes stay behind **Allow configuration changes**. A new install leaves it off. Turn it on under the integration options.

What can be sent:

- `image.cgi` `action=set` for day/night, backlight compensation (including WDR), WDR level, brightness, contrast, sharpness, saturation, IR mode, defog, noise reduction, and flip/mirror.
- `media.cgi` `videoprofile` `action=update` for the main and sub profiles: codec, resolution, frame rate, bitrate, bitrate control, GOP length (`GOVLength`), and WiseStream when that field is on the profile.
- `media.cgi` `wisestream` `action=set` when WiseStream is a channel setting instead of a profile field.

A control is created only when the camera's current view has the value and the camera describes the choices or the minimum and maximum. If `attributes.cgi` has no ranges, a built-in WiseNet X/P list is used and diagnostics mark `capability_source` as `fallback`. A codec change can take a few seconds to show up, so the integration keeps reading the setting back for up to 10 seconds. Accounts, passwords, network, certificates, firmware, reboot, PTZ, and alarm outputs are still refused.

Day/night mode is shown as **Auto**, **Colour**, and **Black and white**. The values sent to the camera remain `Auto`, `Color`, and `BW`.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| HTTP 490, or "account blocked" | Wait for the camera to clear the lockout. Submit the password once in the repair flow. The integration will not retry. |
| Could not connect | Check the host, the port, and whether HTTPS is required. Wave is usually port 7001 with HTTPS. |
| Certificate error | The device is using a self-signed certificate. Turn off **Verify SSL certificate** only if you trust that device. |
| Wave listed no cameras | The account can sign in but `/devices` returned nothing. Confirm the cameras are online in the Wave client. |
| No image or stream controls | **Allow configuration changes** is off, or the camera did not describe that setting. |
| A codec change reports an error after a few seconds | The camera did not keep the new value within 10 seconds. The previous value remains. |
| A detection stays on | Raise or lower **Detection auto-off** in the options. `0` keeps the last report. |
| Event sensors are unavailable | The `monitordiff` stream is down. They come back when it reconnects. They do not stay on a stale "clear". |

Diagnostics are downloaded from the device page. The password, username, serial, and MAC are removed. The attributes response is included, capped at 60 KB.

## Capture script

The fixtures in this repository are synthetic, except `tests/fixtures/xno_a9084r_walk.json`, which is a redacted walk from an XNO-A9084R. The other fixtures follow the field names in Hanwha's public SUNAPI documents.

When you can reach a camera on your LAN:

```bash
export HV_USER='the SUNAPI user'
export HV_PASS='the password'
python scripts/capture.py --host 192.168.42.189 --port 80 --duration 180
```

Credentials are read from `HV_USER` and `HV_PASS` only. `--use-ssl` and `--insecure` cover HTTPS. Output defaults to `hanwha-capture.json`, which is gitignored. The script exits with code 2 on HTTP 490 and never sends `set`, `control`, `update`, `add`, or `remove`.

## Not in this version

- No PTZ, and no relay or alarm-output control.
- No IP Installer discovery, and no ONVIF metadata (object boxes).
- NVR channels are represented, but that path has not been checked against a real recorder.

## Development

Version numbers, tags, and the changelog are described in [CONTRIBUTING.md](CONTRIBUTING.md). The history of each version is in [CHANGELOG.md](CHANGELOG.md).

```bash
python -m pip install -r requirements_test.txt
python scripts/check_version.py
python -m pytest
```

GitHub Actions runs the version check, pytest, [hassfest](https://developers.home-assistant.io/blog/2020/04/16/hassfest/), and [HACS validation](https://www.hacs.xyz/docs/publish/action/).

## Credits and acknowledgements

**Maintainer.** [Innovate and Automate](https://ianda.com.au) maintains this integration (`@ianda-tech`). The copyright notice in [LICENSE](LICENSE) is `Copyright (c) 2026 ianda-tech`. That notice is unchanged.

**Origin.** This repository was not forked from another project. The git history starts here. The SUNAPI client in `custom_components/hanwha_vision/hanwha_sunapi` was written for this integration. Its Digest handshake follows [RFC 7616](https://www.rfc-editor.org/rfc/rfc7616) and is not copied from another SUNAPI library.

**Libraries.** The integration runs inside Home Assistant and uses the HTTP client and ffmpeg that Home Assistant provides. No code was adapted from another camera integration.

**Hanwha Vision documentation.** Camera behaviour follows Hanwha Vision's SUNAPI documents on [STEP](https://step.hanwhavision.com/) (SUNAPI v2.6.8). Wave behaviour follows the Wisenet Wave mediaserver REST API. Those documents are not included in this repository.

**Home Assistant and HACS.** The config flow, entities, and translations follow [Home Assistant](https://www.home-assistant.io/) custom-integration practice. Installation is aimed at [HACS](https://www.hacs.xyz/).

**Logo.** The icon and the logo are the official Hanwha Vision mark. They come from the English RGB horizontal lockup `Hanwha Vision_RGB_EH.ai` in `Hanwha-Vision-EN-CI.zip`, which Hanwha Vision published on its [corporate identity page](https://www.hanwhavision.com/ko/about-us/company/ci/). That page is no longer served at the old address. The zip used here is the copy archived on 18 January 2024: [Wayback Machine](https://web.archive.org/web/20240118105746/https://www.hanwhavision.com/ko/about-us/company/ci/). There is no Hanwha Vision or Wisenet entry in [home-assistant/brands](https://github.com/home-assistant/brands). The square icon is the symbol from that lockup. `dark_logo.png` is the same lockup with the wordmark in white so it remains readable on a dark background. The orange symbol is unchanged.

**Illustrations.** The pictures in `docs/images` were drawn for this README. They are not product photographs and not captures of a live Home Assistant system.

Hanwha Vision, Wisenet and WAVE are trademarks of Hanwha Vision Co., Ltd. This is an unofficial community integration and is not affiliated with or endorsed by Hanwha Vision.

## Licence

MIT. See [LICENSE](LICENSE).
