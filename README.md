# AEROTWIN — Aero Piston Engine Digital Twin (Python)

A Streamlit dashboard for SIH26054 (DRDO — Digital Twin for MALE UAV aero
piston engines). Covers all six lettered sections from the problem
statement (digital twin core, health monitoring, fault detection, AI/ML
layer, simulation & replay, reports & advisory) plus a mission overview.

## Run it

```bash
pip install -r requirements.txt
streamlit run app.py
```

It opens fully populated with simulated telemetry — no hardware needed for
the SIH internal round demo.

## Files

| File | Purpose |
|---|---|
| `app.py` | The dashboard itself — all UI, gauges, charts, fault engine. |
| `telemetry_source.py` | Pluggable data layer. This is the only file that needs to change to go from simulated to real drone data. |
| `requirements.txt` | Dependencies (MAVLink/serial libs are commented out until needed). |

## Wiring in the real drone

`telemetry_source.py` defines a small interface (`TelemetrySource`) with
`connect()` and `read()`. Three implementations are included:

1. **`SimulatedTelemetrySource`** — what runs by default. Generates
   realistic random-walk values for all 23 tracked parameters, and
   supports the "what-if" stress toggles in the sidebar (high altitude,
   hot weather, rapid throttle, endurance).

2. **`MAVLinkTelemetrySource`** — a template for a real MAVLink link
   (Pixhawk-class autopilot, or a GCS bridge). It already maps
   `VFR_HUD`, `SYS_STATUS`, `SCALED_PRESSURE`, `GLOBAL_POSITION_INT`, and
   generic `NAMED_VALUE_FLOAT` messages to the right fields — but you'll
   need to confirm which messages the actual airframe sends for
   engine-specific values (RPM, CHT, EGT, oil pressure, vibration), since
   those aren't part of stock MAVLink and usually come from a custom
   ECU/FADEC bridge message. Update the `field_map` in `read()` once you
   know that.

3. **`SerialJSONTelemetrySource`** — the simplest real-hardware path if
   there's no MAVLink dialect for the engine channel: point it at a
   serial port and it reads one JSON object per line
   (`{"rpm": 3180, "cht_c": 191, ...}`). Any subset of fields is fine.

Switch between them from the sidebar dropdown at runtime — no code change
needed for the simulated-vs-real toggle itself, only for filling in the
real protocol details inside whichever class you use.

## Where the fault/AI logic lives

`app.py`'s `update_from_frame()` function has a small rule-based scoring
function per failure mode (misfire, injector abnormality, cooling
degradation, etc.) based on how far each parameter sits from its nominal
band. This is a reasonable placeholder for the SIH internal pitch — for
the real prototype, swap this for a trained anomaly detector (e.g. an
autoencoder trained on healthy-engine data) without touching the rest of
the dashboard, since everything downstream (fault table, health score,
anomaly chart, recommendations) just reads from `st.session_state.fault_state`.

## On the engine illustration

The airframe diagram is original vector artwork (drawn in-file as SVG),
not a photo — using a real photograph of a DRDO airframe in a
redistributable prototype would need explicit rights/clearance. If you
have an image you're cleared to use (an official DRDO render, or your
own diagram), swap the `uav_svg()` function's return value for
`st.image("your_file.png")` and the sensor-status dots can be laid over
it with `st.markdown` positioning, or simplified to a legend beside the
image instead.

## Where you come in

You mentioned you can help with the backend — the cleanest split is:
you build whatever bridges real engine sensors / CAN bus / ECU data
into either a MAVLink `NAMED_VALUE_FLOAT` stream or a simple JSON-over-serial
line format, and this dashboard consumes it through `telemetry_source.py`
without any UI changes needed.
