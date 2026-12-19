# Smart glasses for the bubble tea line

A hands-free heads-up display (HUD) for the same tasks the hub already schedules. The glasses
show *this* cup's recipe (size, sugar, ice, toppings) at the moment the worker needs it. They
read cup labels with the camera so the step for that cup starts by itself, and they block a
"done" if the worker is holding a different cup. New orders arriving at the counter (POS,
kiosk, QR, GrabFood, foodpanda) pop up and are read aloud.

The device is a **thin client**: scheduling, prep timing and verification all live in the hub.
A new headset or pair of glasses only needs to speak the **Glass Protocol** below. It needs no
kitchen logic.

```
 POS / kiosk / QR ─┐                          ┌─ web simulator (desktop, this repo)
 GrabFood ─────────┼─► Hub ◄── Glass Protocol ─┼─ phone / tablet browser + camera
 foodpanda ────────┘   (dispatcher, prep        ├─ WebXR passthrough (ARCore Android)
                        bins, cup check)         ├─ headset browser window (Vision Pro, Quest)
                                                 └─ native apps (visionOS, Android XR, Android
                                                    glasses, phone relay for tethered glasses)
```

| Monocular HUD, cup verified by camera | Wrong cup blocked |
|---|---|
| ![monocular](images/glass-monocular-verified.jpg) | ![wrong cup](images/glass-wrong-cup.jpg) |
| **Spatial passthrough** (orders / now / prep panels) | **Binocular AR** (station context + "next step here" anchor) |
| ![spatial](images/glass-spatial.jpg) | ![binocular](images/glass-binocular.jpg) |

## Why it fits a bubble tea shop

* **Hands are busy and wet.** Scooping, shaking and sealing leave no hand free for a tablet.
  Voice, temple taps and "look at the cup" replace tapping a screen with gloves on.
* **Every cup is custom.** 2 sizes × 5 sugar levels × 4 ice levels × toppings. Wrong sugar/ice
  or a missing topping is the most common bubble tea complaint. The HUD shows the chips for
  the cup in hand, and the camera check catches the wrong cup before it's sealed.
* **Prep timing decides waiting time.** In simulation, almost all of the hub's benefit in a
  boba shop came from starting the next pot of pearls ~40 min before the bin runs out (see
  `README.md`). The HUD shows bin levels and "cook now" prompts where the worker is looking.

## What runs today

| Where | How | Status |
|---|---|---|
| Desktop browser (Windows/macOS/Linux) | `#/glass/<worker>`: simulated shop you look around in, 4 display profiles, keyboard/voice/touchpad input | Built and tested end to end against the hub and bots |
| Phone or tablet browser | Same page, World = **Real camera**: reads printed QR codes (station markers + cup stickers), HUD over the camera feed ("phone-as-glasses") | Built. QR decode verified (BarcodeDetector + jsQR); live camera not exercised in testing |
| ARCore Android (Chrome) | **Enter AR (WebXR)**: `immersive-ar` session, HUD drawn with the DOM Overlay module over passthrough | Implemented per the WebXR specs; **not verified on hardware** |
| Headset browsers (Apple Vision Pro Safari, Meta Quest Browser) | Open the page as a window in the user's space; spatial profile | Expected to work as a 2D window; world-locked labels need a native port |
| Native apps | Implement the Glass Protocol (JSON over WebSocket) | Not built. See porting notes |

## How the camera "detects"

The glasses read **printed QR codes**, not arbitrary objects:

* a **station marker** at each station, payload `KH:S:<station>` (e.g. `KH:S:sealer`). Print
  them from `#/labels`;
* a **cup sticker** on every cup, payload `KH:C:<order>-<cup>` (e.g. `KH:C:023-2`). Bubble tea
  shops already print a sticker per cup with its sugar/ice/toppings; adding a QR code to that
  sticker is the only change.

QR codes are cheap, readable by any camera, decodable on-device (the Shape Detection API
`BarcodeDetector` where available, else jsQR), and unambiguous about *which* cup is in view. A
generic "cup" detector can't tell cup 023-2 from 031-1. **Only the decoded text is sent to
the hub. Frames never leave the device.**

What the hub does with a sighting (`hub/glass.py`):

| Seen | Effect |
|---|---|
| Station marker | HUD shows that station's context: your tasks there, equipment timers (shaker, sealer, pearl pots), bin levels, waiting cups, and "your task is at the tea bar" if you're in the wrong place |
| The cup for your current step | Green confirmation with the cup's chips. If the step hasn't started, it **starts hands-free** |
| A different cup | What that cup needs next and who has it |
| Saying "done" while the last cup seen (within 12 s) is a *different* cup | **Blocked** as a likely wrong drink. HUD shows a red banner. Pick up the right cup (clears it) or say "confirm" (logged as an override) |
| "Done" with no recent sighting | Allowed, counted as *unverified*. The camera may simply not have seen the label |

Only steps where the labelled serving cup is in hand are checked (toppings, build, pour, seal,
lid). Shaking and blending happen in an unlabelled shaker cup, so they aren't checked.

## Adapting to the device

`employee-app/src/glass/capabilities.js` probes the device using feature detection only: WebXR
`immersive-ar`/`immersive-vr`, camera, native `BarcodeDetector`, speech recognition and
synthesis, touch, and browser hints. It then suggests a profile:

| Profile | For | Layout | Optics |
|---|---|---|---|
| Monocular HUD | Single small display (Glass/Vuzix/RealWear/Ray-Ban Display class) | One card in the corner: cup code, step, chips, one "next" | See-through: additive light, no dark fills |
| Binocular AR | See-through stereo glasses | Card + queue + bins; world-locked "next step here" and "this cup" anchors | See-through |
| Spatial passthrough | Video-passthrough headsets (Vision Pro, Quest 3, Android XR) | Three panels: new orders, now, prep & bins; pinchable buttons | Passthrough: opaque frosted panels |
| Text-only lite | Phone-tethered text displays | Three monochrome lines | See-through, mono |

See-through optics *add light* to the world and can't draw black. The see-through profiles
render bright strokes on transparency (`mix-blend-mode: screen`) so the simulator shows what
the real display would.

Inputs map to the same protocol ops everywhere: Enter/Space or a temple tap = start/done,
swipe = next/prev, long press = repeat, double tap = confirm, plus voice ("done", "start",
"confirm", "repeat", "can't", "orders", "next"). On passthrough headsets, gaze + pinch uses the
on-panel buttons.

## Glass Protocol v1

WebSocket `wss://<hub>/ws/glass/<worker_id>`, JSON text frames. The reference client is
`employee-app/src/glass/protocol.js` (no framework dependency). The reference server is
`hub/glass.py`. Shared constants are in `kitchen_core/glass_protocol.py`.

### Device → hub

```jsonc
{"type": "hello", "v": 1, "sim": false,
 "device": {"app": "my-visionos-app", "profile": "spatial", "platform": "visionOS", "caps": ["camera", "speech_recognition"]}}

{"type": "input", "op": "done", "task_id": "o23-t4", "key": "done-o23-t4-8f2c", "source": "voice"}
// op: start | done | confirm | decline | remake | repeat | orders
// start/done/confirm/decline/remake carry an idempotency key: keep them in an outbox and
// replay until acknowledged (Wi-Fi drops). task_id may be omitted = current task.

{"type": "vision", "payload": "KH:C:023-2", "confidence": 0.98, "source": "camera",
 "bbox": {"x": 412, "y": 220, "w": 96, "h": 96}}
// or {"type": "vision", "kind": "station", "value": "sealer"}; throttle to ~1 per 1.5 s per value

{"type": "ping"}
```

### Hub → device

```jsonc
{"type": "hud", "v": 1, "now": 5321.4, "scale": 1, "clock_base_hour": 13, "shop": "boba",
 "worker": {"id": "w2", "name": "Toppings & seal", "station": "toppings"},
 "focus": {                                   // the card to show now (null = stand by)
   "task_id": "o23-t4", "title": "Scoop Pearls", "station": "toppings", "station_name": "Toppings",
   "state": "assigned",                       // assigned -> show START; in_progress -> show DONE
   "reason": "Rider arrives in 3 min", "micro": false, "timer_until": null,
   "cup": {"code": "023-2", "summary": "L · Classic Milk Tea · 25% sugar · Less ice · +Pearls",
           "chips": [{"k": "size", "v": "L"}, {"k": "sugar", "v": "25%"}, {"k": "ice", "v": "Less ice"}, {"k": "topping", "v": "Pearls"}],
           "unit": 2, "of": 3},
   "verify": "cup",                           // camera check applies to this step
   "speak": "Cup 023-2. L, Classic Milk Tea, 25% sugar, Less ice, +Pearls. Scoop Pearls."},
 "queue": [{"title": "Seal cup", "order": "021", "reason": "Quick task"}],
 "timers": [/* this worker's equipment timers: shaker, sealer, pots */],
 "bins": [{"item": "pearls", "label": "Tapioca pearls", "qty": 12, "fill": 0.15, "time_to_empty": 540,
           "status": "low", "cooking": 1, "ready_in": 1260}],
 "station": {/* context of the last station marker seen, or null */},
 "seen_cup": "023-2", "pending_confirm": null,
 "feed": [{"code": "024", "channel": "grabfood", "cups": 2, "lines": ["M · Taro Milk Tea · 75% sugar · ..."]}],
 "alerts": [{"id": 7, "level": "ok", "text": "✓ 023-2 · L · Classic Milk Tea ...", "code": "cup_ok", "t": 5320.9}],
 "current": {...}, "paused": [...], "next_up": [...]}   // raw task views (same as the employee app)

{"type": "event", "event": "new_order", "code": "024", "channel": "grabfood", "cups": 2,
 "lines": ["..."], "speak": "New grabfood order 024: 2 drinks"}

{"type": "vision_ack", "kind": "cup", "value": "023-2", "result": "match", "cup": {...}, "alert": {...}}
{"type": "ack", "key": "done-o23-t4-8f2c", "ok": false, "error": "wrong_cup",
 "alert": {"level": "error", "expected": "023-2", "seen": "031-1", "text": "Wrong cup? ..."}}
{"type": "say", "text": "..."}                 // reply to op=repeat / op=orders
{"type": "reset"}                              // the hub started a new run
```

`hud` is re-sent whenever its content changes, and is idempotent. Render the latest one.
Prioritise `pending_confirm`, then `alerts` by level (error > warn > ok > info). Clients should
truncate text to their profile and may speak `focus.speak` and `event.speak`.

REST helpers: `GET /api/glass/labels` (printable payloads), `GET /api/glass/world` (scene
snapshot), `GET /api/glass/<worker>/hud` (polling fallback).

## Porting notes

Platform capabilities and SDK terms change often. Treat the notes below as where to start
and **verify against each vendor's current documentation** before committing to a device.

* **WebXR browsers (ARCore Android phones, Android XR Chrome).** This build. "Enter AR" requests
  `immersive-ar` with the `dom-overlay` feature, so the same HTML HUD draws over passthrough.
  While in an XR session the page generally can't also read the camera through `getUserMedia`;
  use voice/tap there, or the WebXR raw camera access feature where the browser offers it.
* **Apple Vision Pro.** Today: open the page in Safari as a window (spatial profile). Native:
  a visionOS app using SwiftUI windows for the panels and RealityKit attachments for
  world-anchored labels, with `URLSessionWebSocketTask` for the protocol. ARKit image tracking
  can recognise the printed *station markers* as reference images. Reading *cup stickers* needs
  camera frames, which visionOS restricts to its enterprise main-camera API (entitlement
  required).
* **Meta Quest 3 / 3S.** Today: Quest Browser window or WebXR passthrough. Native (Unity or Meta
  Spatial SDK): Meta's Passthrough Camera API provides frames for on-device QR decoding. Check
  current availability and permissions.
* **Android display glasses (Vuzix, RealWear, Google Glass Enterprise Edition 2, which Google
  stopped selling in 2023).** Native Android app: OkHttp WebSocket client, CameraX + ML Kit
  barcode scanning, monocular profile. On RealWear, use its voice-command conventions instead
  of buttons.
* **Phone-tethered text displays (Even Realities G1, Brilliant Labs Frame, Meta Ray-Ban Display
  class).** A companion phone app holds the protocol connection and forwards the *lite* card
  (three short lines) over the vendor's SDK. Whether third-party apps can draw on the display or
  use the glasses' camera depends on each vendor's developer program.

Whatever the device, keep the thin-client contract: decode QR codes on the device, send
`vision`/`input`, render `hud`. The hub stays the single source of truth, so mixed fleets (some
staff on glasses, some on tablets, some on the wall KDS) work at the same time.

## Privacy, safety and hygiene (Singapore)

* **Staff data (PDPA).** Notify staff what the glasses collect and why. The camera check sends
  only decoded label text, never frames. Per-worker data is used for assignment and ETAs, not
  ranking. Provide an override ("confirm", "can't now") and log it transparently.
* **Customers.** Head-worn cameras near the counter can see customers. Decode on the device,
  store no video, put up visible signage, and consider markers that only face staff.
* **Hands-free means no touching a device with gloves.** Voice and gaze come first. Clean and
  sanitise shared head-worn devices between shifts, and check the outlet's SOPs and SFA
  guidance.
* **Attention.** Keep the HUD glanceable: one card, a few chips. Never show animated content
  while someone is carrying hot liquid or working the sealer.

## Trying it

```bash
scripts/demo-glass.sh w2 2          # bubble tea rush at 2x speed, you are w2, bots do the rest
# open http://localhost:8000/#/glass/w2  (F = pick up my cup, G = grab a wrong cup, Enter = start/done)
```

Real camera: open `#/labels`, print the station markers and cup stickers, then open
`#/glass/<worker>` on a phone, choose World → **Real camera**, and point it at the labels.

Measured in the SIL restaurant (`sil/staff_sim.py`, `GLASS_BOTS=w1,w2`, 5% wrong-cup rate):
the two glass-wearing bots picked up 5 wrong cups and the hub caught all 5. The bot without
glasses sent 3 of 3 out wrong. The simulated camera always reads the label in hand, so this
shows the mechanism works end to end. It is **not** a real-world catch rate, which will depend
on label size, lighting, angle and how consistently staff look at the cup.
