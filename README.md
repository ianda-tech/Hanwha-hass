# Hanwha Vision for Home Assistant

A [HACS](https://hacs.xyz/) custom integration for Hanwha Vision (Wisenet) cameras and NVRs. It speaks [SUNAPI](https://step.hanwhavision.com/) (`/stw-cgi`) over HTTP with Digest authentication. The domain is `hanwha_vision`.

This build is **read-only**. It does not change image settings, event rules, passwords, PTZ, or alarm outputs. A wrong password is sent through the Digest handshake once. **HTTP 490 (account blocked) stops every further sign-in attempt** and asks Home Assistant to reauthenticate. The integration will not keep trying.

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

Person, line crossing, and loitering are mapped from both native SUNAPI names and WiseAI `OpenSDK` events:

| Sensor | Confirmed names | Assumed until a capture |
| --- | --- | --- |
| Person | `ObjectDetection` with `ObjectTypes` or WiseAI `ClassTypes` of `Person`; `ObjectDetection.Person`; `Human` | `People`, `Pedestrian` |
| Line crossing | `VideoAnalytics.Passing`; WiseAI `AppEvent=LineCrossing` with `RuleIndex` and `RuleName` (for example `LineCross`) | `LineCross`, `VirtualLine` |
| Loitering | `VideoAnalytics.Loitering`; virtual-area mode `Loitering` | WiseAI `AppEvent=Loitering` or `LoiteringDetection`; an `IvaArea` event whose action or mode is loitering |
| Tailgating | — | Any event or rule whose name contains `tailgat` (`Tailgating`, `TailgatingDetection`, a line rule named for tailgating). The XNO-A9084R datasheet does not list tailgating; it lists social distancing, so `SocialDistancing` is also mapped onto this sensor until a `monitordiff` capture shows the firmware's real token. |

Anything that still does not match is published on `hanwha_vision_event` with its original name. Run `scripts/capture.py` while someone triggers the rule if the sensor stays off.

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

## Development

```bash
python -m pip install -r requirements_test.txt
python -m pytest
```

GitHub Actions runs pytest, [hassfest](https://developers.home-assistant.io/blog/2020/04/16/hassfest/), and [HACS validation](https://www.hacs.xyz/docs/publish/action/).

## Not in this version

- No PTZ, no relay or alarm-output control, no day/night or WDR changes.
- No IP Installer discovery and no ONVIF metadata (object boxes).
- NVR channel devices are represented when `DeviceType` says the unit is an NVR, but that path is not yet backed by a real recorder capture.
- Plate text and face images are stripped from events, the bus payload, and diagnostics. They are not stored.

## Licence

MIT. See [LICENSE](LICENSE).
