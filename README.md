# Hanwha Vision for Home Assistant

A [HACS](https://hacs.xyz/) custom integration for Hanwha Vision (Wisenet) cameras and NVRs. It speaks [SUNAPI](https://step.hanwhavision.com/) (`/stw-cgi`) over HTTP with Digest authentication. The domain is `hanwha_vision`.

A direct camera speaks SUNAPI. A Wisenet Wave server can be added instead, and each camera it lists becomes a device. Image and stream changes stay behind **Allow configuration changes**. A wrong password is sent through the Digest handshake once. **HTTP 490 (account blocked) stops every further sign-in attempt** and asks Home Assistant to reauthenticate. The integration will not keep trying.

The SUNAPI client lives in this repository at `custom_components/hanwha_vision/hanwha_sunapi` so a HACS install does not need a separate package. It is not a copy of any other SUNAPI project.

Official SUNAPI behaviour is described in Hanwha's STEP documents (SUNAPI v2.6.8). Those PDFs are not included here.

## What you get

- Config flow: host, port, username, password, HTTPS, and certificate verification.
- Reauthentication when the camera rejects or blocks the account, and a reconfigure flow for the address.
- Options for the sub stream and the diagnostic device sensors.
- Device registry entry from `system.cgi?msubmenu=deviceinfo` (model, firmware, serial, MAC).
- Main and sub camera entities. Stream URLs come from `media.cgi?msubmenu=streamuri` (`rtsp://<ip>:554/profileN/media.smp`). Credentials are added only when Home Assistant opens the stream.
- A snapshot from `video.cgi?msubmenu=snapshot`.
- Binary sensors from the long-poll event stream `eventstatus.cgi?msubmenu=eventstatus&action=monitordiff&SchemaBased=True`: motion, tamper, audio, person, vehicle, face, licence plate, line crossing, tailgating, loitering, intrusion, enter, exit, and appear. Person, line crossing, loitering, and tailgating are enabled by default. Audio classification, defocus, fog, and vehicle sub-types are created disabled; enable them from the entity registry if the camera sends them. When an event names a WiseAI or IVA rule, the binary sensor attribute `rule_name` (and `rule_id`) carries it.
- Alarm input and output *state* when `io.cgi` lists them. Nothing is switched.
- A WiseAI "running" sensor when `opensdk.cgi` reports the app.
- An analytics event entity for occurrences, plus a Home Assistant event `hanwha_vision_event` for every stream update, including event names this integration does not recognise.
- DHCP discovery for the Hanwha OUIs `e4:30:22` and `00:09:18`.
- A diagnostics download with the password, username, serial, and MAC removed.

While the event stream is down, event binary sensors go `unavailable` rather than staying on a stale "clear".

### Event names

On the XNO-A9084R the WiseAI name is `OpenSDK.<App>.<AppEvent>` (seen as `OpenSDK.WiseAI.LineCrossing` and the same `AppEvent` in the source). The app id is ignored. A 9 November 2026 walk is in `tests/fixtures/xno_a9084r_walk.json`.

| Sensor | Confirmed on this camera | Also accepted |
| --- | --- | --- |
| Person | `ObjectType=Person` on `OpenSDK.WiseAI.ObjectCounting` (rule `South`). A count of zero stays off. `ClassTypes` or `ObjectType` of `Person` with state on, or a count above zero, turns the person sensor on. This walk's `ObjectDetection` was `ClassTypes` `Vehicle Vehicle.Car`, so person did not trip | `Human`, `People`, `Pedestrian` |
| Line crossing | `OpenSDK.WiseAI.LineCrossing`, rule `FrontYard`, `RuleIndex` 4, `Action` `Right` while active | `VideoAnalytics.Passing` |
| Intrusion | `OpenSDK.WiseAI.IvaArea` with `Action=Intrusion`, rule `name1`. An empty `Action` is the clear | `Enter`, `Exit`, and `Appear` follow `Action` |
| Loitering | not seen in this walk | `IvaArea` or `Loitering` whose `Action` is `Loitering`; `VideoAnalytics.Loitering` |
| Tailgating | `OpenSDK.WiseAI.TailgatingDetection`, rule `name1` | any name containing `tailgat` |
| Motion | plain `MotionDetection`, and `OpenSDK.WiseAI.MotionDetectionArea` rule `Motion` | |
| Social distancing | `OpenSDK.WiseAI.SocialDistancingViolation`. It is not tailgating. The sensor is disabled until enabled | |
| Mask | `OpenSDK.WiseAI.MaskDetection`. The sensor is disabled until enabled | |

The first time a rule is seen, an extra binary sensor is added, named like `Line crossing FrontYard`, using `RuleName` and `RuleIndex`. The aggregate sensor stays as well. WiseAI rule ids are stored as `AppEvent:RuleIndex` (for example `LineCrossing:4`) so a WiseAI motion area does not share state with native `MotionDetection` ROI 1. Names that still do not match are published on `hanwha_vision_event`.

## Wisenet Wave

Choose **Wisenet Wave server** in the setup form. The host is the Wave server, usually HTTPS port **7001**. The integration signs in, lists every camera, and creates a Home Assistant device for each one.

Video is the server's RTSP stream (`rtsp://<wave>:7001/<camera id>`), so playback goes through Wave. When a camera URL is reachable and a SUNAPI account is available (the credentials Wave stored, or the optional camera username and password), that camera gets the same event sensors and the same two-way image and stream controls as a camera added directly. If the camera is not reachable from Home Assistant, motion and analytics come from the Wave event log instead, and two-way settings are limited to the advanced parameters Wave itself returns.

## Other integrations

The integration can sit next to UniFi Protect and Home Assistant's ONVIF integration. It does not replace either of them.

## Install with HACS

1. In HACS, open **Integrations** → **⋮** → **Custom repositories**.
2. Add `https://github.com/ianda-tech/Hanwha-hass` as category **Integration**.
3. Install **Hanwha Vision** and restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration → Hanwha Vision**.

Minimum Home Assistant version: **2025.1**.

### Manual install

Copy `custom_components/hanwha_vision` into your Home Assistant `config/custom_components` directory and restart.

## Setup

Use a **User**-level SUNAPI account if you can create one. Device info, stream URIs, and the event stream are available to that level. Admin-only calls (the event schema, some capability pages) are optional and skipped when the camera refuses them.

Five bad logins block the account on the camera (HTTP 490). If that happens:

1. Wait until the camera clears the block. Do not keep submitting the form.
2. Open the reauthentication repair and submit the correct password **once**.

HTTPS is recommended. Turn off certificate verification only for a camera whose self-signed certificate you accept.

The options flow can hide the sub stream and the model / firmware / CGI / Open SDK sensors. The event stream itself always runs.

## Capture script

The fixtures in this repository are **synthetic**. They follow the field names in Hanwha's public SUNAPI documents. They are **not** a recording from a real XNO-A9084R (or any other camera).

When you can reach a camera on your LAN, run the read-only capture and use it to replace those fixtures later:

```bash
export HV_USER='the SUNAPI user'
export HV_PASS='the password'
python scripts/capture.py --host 192.168.42.189 --port 80 --duration 180
```

- Credentials are read from `HV_USER` and `HV_PASS` only. There are no password arguments, so they do not land in the shell history.
- `--use-ssl` and `--insecure` cover HTTPS.
- `--duration` is how many seconds of `monitordiff` to record (default 180, maximum 600). Walk or drive through the scene if you want person, vehicle, and line events in the file.
- Output defaults to `hanwha-capture.json`, which is gitignored. Serials, MAC addresses, and the host are replaced. Review the file before sharing it. It can still contain site-specific names.

The script exits with code 2 on HTTP 490 and does not try again. It never sends `set`, `control`, `update`, `add`, or `remove`.

## Configuration changes

Version 0.3.0 can change image and stream settings when **Allow configuration changes** is on. A Wisenet Wave server uses the same option for two-way settings on each camera it can reach. A codec change can take a few seconds to show up, so the integration keeps reading the setting back for up to 10 seconds before reporting that the camera rejected it. New installs leave it off. Turn it on under the integration options. Ranges come from `attributes.cgi` when the camera describes them. If that document has no ranges, the integration uses a built-in WiseNet X/P list (day/night, sharpness 1–32, WDR, and profile frame rate, bitrate and the resolutions the profile view already lists) and diagnostics mark `capability_source` as `fallback`. The diagnostics download also includes the attributes response (first 60 KB, no credentials) and the camera, image and profile view key names.

Person, face, plate and vehicle detections turn off about 10 seconds after the last report. The camera often sends only `state: true` for those. The delay is **Detection auto-off** in the options (0 keeps the last report). A reconnect does not restore a stale detection from the camera's stored snapshot. Motion, line crossing and intrusion still follow the clear the camera sends. The generic sensors are named `Any person` and so on, next to the per-rule sensor.

What is sent is limited to:

- `image.cgi` `action=set` for day/night, backlight compensation (including WDR), WDR level, brightness, contrast, sharpness, saturation, IR mode, defog, noise reduction, and flip/mirror.
- `media.cgi` `videoprofile` `action=update` for the main and sub profiles: codec, resolution, frame rate, bitrate, bitrate control, GOP length (SUNAPI's `GOVLength`), and WiseStream when that field is on the profile.
- `media.cgi` `wisestream` `action=set` when WiseStream is a channel setting instead of a profile field.

A control is created only when the camera's current view has the value and `attributes.cgi` lists the choices or the minimum and maximum. Sliders wait until the drag settles. Changes are sent one at a time. Each change is read back; if the camera does not keep it, Home Assistant reports an error and the entity stays on the previous value. Profile changes refresh the RTSP URIs afterwards.

Accounts, passwords, network, certificates, firmware, and reboot are still refused.

Which of these the XNO-A9084R actually exposes, and the exact WiseStream token, still has to be confirmed from `attributes.cgi` on that camera. The names above are the SUNAPI fields. The legal values are not guessed.

## Development

```bash
python -m pip install -r requirements_test.txt
python -m pytest
```

GitHub Actions runs pytest, [hassfest](https://developers.home-assistant.io/blog/2020/04/16/hassfest/), and [HACS validation](https://www.hacs.xyz/docs/publish/action/).

## Not in this version

- No PTZ and no relay or alarm-output control. Day/night, WDR, and stream profile changes are available only when configuration changes are enabled, and only for values the camera's attributes list.
- No IP Installer discovery and no ONVIF metadata (object boxes).
- NVR channel devices are represented when `DeviceType` says the unit is an NVR, but that path is not yet backed by a real recorder capture.
- Plate text and face images are stripped from events, the bus payload, and diagnostics. They are not stored.

## Licence

MIT. See [LICENSE](LICENSE).
