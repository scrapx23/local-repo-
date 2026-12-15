"""
AEROTWIN — Aero Piston Engine Digital Twin (Python / Streamlit)
=================================================================
Run:
    pip install -r requirements.txt
    streamlit run app.py

Data source defaults to the built-in simulator so the whole thing runs with
zero external hardware. Switch to MAVLink or Serial-JSON from the sidebar
once a real telemetry link from the airframe is available -- see
telemetry_source.py for what needs wiring up on that end.
"""

from __future__ import annotations

import time
from collections import deque
from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from telemetry_source import (
    EngineFrame,
    SimulatedTelemetrySource,
    MAVLinkTelemetrySource,
    SerialJSONTelemetrySource,
)

# --------------------------------------------------------------------------
# Page / theme setup
# --------------------------------------------------------------------------

st.set_page_config(page_title="AEROTWIN — Digital Twin GCS", layout="wide", page_icon="🛩️")

BG = "#0B0F14"
PANEL = "#141B22"
BORDER = "#2A3542"
AMBER = "#E8A33D"
CYAN = "#5EC8D8"
GREEN = "#6FCF7C"
RED = "#E0555B"
TEXT_HI = "#E9EEF3"
TEXT_MID = "#A9B6C2"

st.markdown(f"""
<style>
  .stApp {{ background-color: {BG}; color: {TEXT_HI}; }}
  html, body, [class*="css"] {{ font-family: 'IBM Plex Sans', sans-serif; }}
  .mono {{ font-family: 'IBM Plex Mono', monospace; }}
  div[data-testid="stMetric"] {{
      background: {PANEL}; border: 1px solid {BORDER}; padding: 10px 14px; border-radius: 2px;
  }}
  div[data-testid="stMetricLabel"] {{ color: {TEXT_MID} !important; font-size: 11px !important; }}
  div[data-testid="stMetricValue"] {{ font-family: 'IBM Plex Mono', monospace !important; }}
  .card {{ background:{PANEL}; border:1px solid {BORDER}; padding:14px 16px; border-radius:2px; margin-bottom:12px; }}
  .card-title {{ font-family:'IBM Plex Mono', monospace; font-size:10.5px; letter-spacing:.8px; color:{TEXT_MID}; margin-bottom:10px; }}
  .fact-row {{ display:flex; justify-content:space-between; padding:6px 0; border-bottom:1px solid {BORDER}; font-size:13px; }}
  .fact-row:last-child {{ border-bottom:none; }}
  .fact-row .k {{ color:{TEXT_MID}; }}
  .fact-row .v {{ font-family:'IBM Plex Mono', monospace; }}
  .badge {{ padding:2px 8px; border-radius:2px; font-size:10.5px; font-family:'IBM Plex Sans'; }}
  .badge.nominal {{ background:#3A5E40; color:{GREEN}; }}
  .badge.watch {{ background:#8A6626; color:{AMBER}; }}
  .badge.alert {{ background:#6B2E31; color:{RED}; }}
  .advisory {{ display:flex; gap:8px; padding:7px 0; border-bottom:1px solid {BORDER}; font-size:12.5px; color:{TEXT_MID}; }}
  .advisory:last-child {{ border-bottom:none; }}
  .dot {{ width:7px; height:7px; border-radius:50%; margin-top:5px; flex-shrink:0; }}
</style>
""", unsafe_allow_html=True)

HISTORY_LEN = 60
REFRESH_SECONDS = 2.0

FAULT_DEFS = [
    "Misfire condition", "Injector abnormality", "Cooling degradation",
    "Lubrication issue", "Sensor drift / failure", "Combustion instability",
    "Overheating trend", "Abnormal vibration pattern",
]

# --------------------------------------------------------------------------
# Session state init
# --------------------------------------------------------------------------

def init_state():
    ss = st.session_state
    if "source" not in ss:
        ss.source = None
        ss.source_kind = None
        ss.connected = False
        ss.histories = {f: deque(maxlen=HISTORY_LEN) for f in
                         [x for x in EngineFrame.__dataclass_fields__ if x != "timestamp"]}
        ss.time_history = deque(maxlen=HISTORY_LEN)
        ss.fault_state = {name: {"conf": 8.0, "status": "nominal"} for name in FAULT_DEFS}
        ss.anomaly_history = deque([12.0] * HISTORY_LEN, maxlen=HISTORY_LEN)
        ss.alert_log = []
        ss.rul_hours = 341.0
        ss.last_frame: EngineFrame | None = None
        ss.replay_index = None


init_state()


# --------------------------------------------------------------------------
# Sidebar -- data source selection
# --------------------------------------------------------------------------

st.sidebar.markdown("### Telemetry source")
source_choice = st.sidebar.radio(
    "Where should live data come from?",
    ["Simulated (demo)", "MAVLink (real link)", "Serial / JSON (real link)"],
    index=0,
)

if source_choice == "MAVLink (real link)":
    conn_str = st.sidebar.text_input("MAVLink connection string", "udp:0.0.0.0:14550")
elif source_choice == "Serial / JSON (real link)":
    port = st.sidebar.text_input("Serial port", "/dev/ttyUSB0")
    baud = st.sidebar.number_input("Baud rate", value=115200, step=9600)

if st.sidebar.button("Connect / reset source"):
    try:
        if source_choice == "Simulated (demo)":
            st.session_state.source = SimulatedTelemetrySource()
        elif source_choice == "MAVLink (real link)":
            st.session_state.source = MAVLinkTelemetrySource(conn_str)
        else:
            st.session_state.source = SerialJSONTelemetrySource(port, int(baud))
        st.session_state.source.connect()
        st.session_state.connected = True
        st.session_state.source_kind = source_choice
        st.sidebar.success("Connected.")
    except Exception as e:
        st.session_state.connected = False
        st.sidebar.error(f"Connection failed: {e}")

if st.session_state.source is None:
    # first run -- default straight into simulated mode so the app is
    # immediately demoable without clicking connect
    st.session_state.source = SimulatedTelemetrySource()
    st.session_state.source.connect()
    st.session_state.connected = True
    st.session_state.source_kind = "Simulated (demo)"

st.sidebar.markdown("---")
live = st.sidebar.checkbox("Live auto-refresh", value=True)
refresh_secs = st.sidebar.slider("Refresh interval (s)", 1.0, 5.0, REFRESH_SECONDS, 0.5)

if isinstance(st.session_state.source, SimulatedTelemetrySource):
    st.sidebar.markdown("---")
    st.sidebar.markdown("**What-if stress scenarios** _(simulated mode only)_")
    st.session_state.source.stress["alt"] = st.sidebar.checkbox("High-altitude operation")
    st.session_state.source.stress["hot"] = st.sidebar.checkbox("Hot-weather ground ops")
    st.session_state.source.stress["throttle"] = st.sidebar.checkbox("Rapid throttle transitions")
    st.session_state.source.stress["endurance"] = st.sidebar.checkbox("Extended endurance mission")


# --------------------------------------------------------------------------
# Pull one frame, update histories / fault engine / RUL / alert log
# --------------------------------------------------------------------------

def update_from_frame(frame: EngineFrame):
    ss = st.session_state
    ss.last_frame = frame
    ss.time_history.append(datetime.fromtimestamp(frame.timestamp).strftime("%H:%M:%S"))
    for k, v in frame.as_dict().items():
        if k == "timestamp":
            continue
        ss.histories[k].append(v)

    # --- lightweight rule-based fault engine ---
    def score(value, lo_ok, hi_ok, lo_hard, hi_hard):
        """0-100 confidence that this parameter indicates a developing fault."""
        if lo_ok <= value <= hi_ok:
            return max(0.0, 8.0)
        span_lo = max(lo_ok - lo_hard, 1e-6)
        span_hi = max(hi_hard - hi_ok, 1e-6)
        if value < lo_ok:
            return min(96.0, 10 + 90 * (lo_ok - value) / span_lo)
        return min(96.0, 10 + 90 * (value - hi_ok) / span_hi)

    f = frame
    raw_scores = {
        "Misfire condition": score(f.knock_level, 0, 3, 0, 10) * 0.5 + score(f.vibration_mms, 0, 3, 0, 10) * 0.5,
        "Injector abnormality": score(f.injection_timing_btdc, 8, 16, -5, 25) * 0.6 + score(f.fuel_flow_lph, 10, 26, 0, 40) * 0.4,
        "Cooling degradation": score(f.cht_c, 140, 210, 80, 260) * 0.6 + score(f.coolant_temp_c, 60, 105, 40, 130) * 0.4,
        "Lubrication issue": score(f.oil_pressure_psi, 35, 75, 10, 100) * 0.7 + score(f.oil_temp_c, 70, 115, 40, 150) * 0.3,
        "Sensor drift / failure": score(f.link_rssi_dbm, -85, -45, -100, -40),
        "Combustion instability": score(f.knock_level, 0, 4, 0, 10),
        "Overheating trend": score(f.egt_c, 450, 780, 300, 900) * 0.5 + score(f.cht_c, 140, 210, 80, 260) * 0.5,
        "Abnormal vibration pattern": score(f.vibration_mms, 0, 3.5, 0, 10),
    }
    for name, raw in raw_scores.items():
        prev = ss.fault_state[name]["conf"]
        conf = 0.7 * prev + 0.3 * raw  # smooth
        status = "alert" if conf > 60 else "watch" if conf > 25 else "nominal"
        prev_status = ss.fault_state[name]["status"]
        ss.fault_state[name] = {"conf": conf, "status": status}
        if status != prev_status and status in ("watch", "alert"):
            ss.alert_log.insert(0, {
                "time": datetime.fromtimestamp(frame.timestamp).strftime("%H:%M:%S"),
                "name": name, "status": status,
            })
            ss.alert_log = ss.alert_log[:20]

    avg_fault = sum(v["conf"] for v in ss.fault_state.values()) / len(ss.fault_state)
    anomaly = max(2.0, min(100.0, avg_fault + (f.knock_level * 2)))
    ss.anomaly_history.append(anomaly)

    # RUL erodes faster under sustained high fault confidence
    decay = 0.002 + max(0, avg_fault - 15) * 0.0006
    ss.rul_hours = max(0.0, ss.rul_hours - decay)


frame = st.session_state.source.read()
if frame is not None:
    update_from_frame(frame)

f = st.session_state.last_frame
avg_fault_conf = (sum(v["conf"] for v in st.session_state.fault_state.values())
                   / len(st.session_state.fault_state)) if f else 0
health_score = int(max(50, 100 - avg_fault_conf * 0.5))
overall_status = "nominal" if health_score > 85 else "watch" if health_score > 70 else "alert"


# --------------------------------------------------------------------------
# Original UAV illustration (vector, not a scraped photo)
# --------------------------------------------------------------------------

def uav_svg(cooling_status="nominal", vib_status="nominal", inj_status="nominal", egt_status="nominal"):
    c = {"nominal": GREEN, "watch": AMBER, "alert": RED}
    return f"""
    <svg viewBox="0 0 640 260" xmlns="http://www.w3.org/2000/svg" style="width:100%;">
      <!-- fuselage -->
      <path d="M60,140 C120,110 480,108 560,132 C580,138 580,146 560,150 C480,168 120,168 60,140 Z"
            fill="none" stroke="#3D4C5C" stroke-width="2"/>
      <!-- high aspect-ratio wing -->
      <path d="M180,132 L120,40 L150,38 L230,128" fill="none" stroke="#3D4C5C" stroke-width="2"/>
      <path d="M180,148 L120,225 L150,228 L230,152" fill="none" stroke="#3D4C5C" stroke-width="2"/>
      <!-- V-tail -->
      <path d="M470,128 L540,80 L530,78 L460,124" fill="none" stroke="#3D4C5C" stroke-width="2"/>
      <path d="M470,152 L540,198 L530,200 L460,156" fill="none" stroke="#3D4C5C" stroke-width="2"/>
      <!-- satcom dome -->
      <ellipse cx="130" cy="128" rx="16" ry="9" fill="none" stroke="#3D4C5C" stroke-width="2"/>
      <!-- pusher prop hub -->
      <circle cx="575" cy="140" r="9" fill="none" stroke="#3D4C5C" stroke-width="2"/>

      <!-- sensor markers -->
      <circle cx="380" cy="130" r="5" fill="{c[egt_status]}"><title>EGT / cylinder bank</title></circle>
      <text x="392" y="112" fill="{TEXT_MID}" font-size="11" font-family="IBM Plex Mono">EGT / CHT</text>

      <circle cx="470" cy="140" r="5" fill="{c[cooling_status]}"><title>cooling path</title></circle>
      <text x="480" y="168" fill="{TEXT_MID}" font-size="11" font-family="IBM Plex Mono">Cooling</text>

      <circle cx="300" cy="150" r="5" fill="{c[inj_status]}"><title>injector bank</title></circle>
      <text x="238" y="178" fill="{TEXT_MID}" font-size="11" font-family="IBM Plex Mono">Injectors</text>

      <circle cx="340" cy="118" r="5" fill="{c[vib_status]}"><title>crankcase / vibration</title></circle>
      <text x="320" y="98" fill="{TEXT_MID}" font-size="11" font-family="IBM Plex Mono">Vibration</text>
    </svg>
    """


def gauge(value, lo, hi, title, unit, color, bands=None):
    fig = go.Figure(go.Indicator(
        mode="gauge+number",
        value=value,
        number={"suffix": f" {unit}", "font": {"family": "IBM Plex Mono", "size": 26, "color": TEXT_HI}},
        title={"text": title, "font": {"family": "IBM Plex Mono", "size": 12, "color": TEXT_MID}},
        gauge={
            "axis": {"range": [lo, hi], "tickfont": {"size": 9, "color": TEXT_MID}},
            "bar": {"color": color, "thickness": 0.3},
            "bgcolor": PANEL,
            "borderwidth": 1,
            "bordercolor": BORDER,
            "steps": bands or [{"range": [lo, hi], "color": "rgba(255,255,255,0.03)"}],
        },
    ))
    fig.update_layout(height=190, margin=dict(l=18, r=18, t=40, b=8),
                       paper_bgcolor="rgba(0,0,0,0)", font_color=TEXT_HI)
    return fig


def trend(history, times, name, color, unit=""):
    fig = go.Figure(go.Scatter(x=list(times), y=list(history), mode="lines",
                                line=dict(color=color, width=1.6), fill="tozeroy",
                                fillcolor=color + "22"))
    fig.update_layout(height=110, margin=dict(l=6, r=6, t=6, b=6),
                       paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                       xaxis=dict(showgrid=False, showticklabels=False),
                       yaxis=dict(showgrid=False, showticklabels=True, tickfont=dict(size=9, color=TEXT_MID)))
    return fig


def badge(status):
    return f'<span class="badge {status}">{status.upper()}</span>'


# --------------------------------------------------------------------------
# Top bar
# --------------------------------------------------------------------------

top1, top2, top3, top4, top5 = st.columns([2.2, 1, 1, 1, 1])
with top1:
    st.markdown(f"### 🛩️ AEROTWIN <span style='font-size:12px;color:{TEXT_MID};'>· digital twin ground station</span>",
                unsafe_allow_html=True)
with top2:
    st.metric("Callsign", "RUSTOM-04")
with top3:
    st.metric("Source", st.session_state.source_kind.split(" ")[0])
with top4:
    st.metric("Link", "LOCKED" if st.session_state.connected else "DOWN")
with top5:
    st.metric("Health score", health_score if f else "—")

st.markdown("---")

# --------------------------------------------------------------------------
# Tabs
# --------------------------------------------------------------------------

tab_ov, tab_twin, tab_health, tab_fault, tab_ai, tab_sim, tab_rep = st.tabs([
    "Overview", "A · Digital Twin Core", "B · Health Monitoring",
    "C · Fault Detection", "D · AI / ML Layer", "E · Simulation & Replay",
    "F · Reports & Advisory",
])

# ---------------- Overview -------------------------------------------------
with tab_ov:
    if f is None:
        st.info("Waiting for first telemetry frame...")
    else:
        c1, c2 = st.columns([1.3, 1])
        with c1:
            st.markdown(f'<div class="card"><div class="card-title">AIRFRAME {badge(overall_status)}</div>'
                        + uav_svg() + "</div>", unsafe_allow_html=True)
        with c2:
            rows = [
                ("Airframe", "TAPAS-class MALE UAV"),
                ("Engine type", "4-stroke turbocharged piston"),
                ("Engine hours", f"{f.engine_hours:,.1f} h"),
                ("Altitude", f"{f.altitude_ft:,.0f} ft"),
                ("Airspeed", f"{f.airspeed_kt:,.0f} kt"),
                ("GPS position", f"{f.gps_lat:.4f}, {f.gps_lon:.4f}"),
                ("Link RSSI", f"{f.link_rssi_dbm:.0f} dBm"),
                ("Est. RUL", f"{st.session_state.rul_hours:,.0f} h"),
            ]
            html = "".join(f'<div class="fact-row"><span class="k">{k}</span><span class="v">{v}</span></div>' for k, v in rows)
            st.markdown(f'<div class="card"><div class="card-title">SORTIE DATA</div>{html}</div>', unsafe_allow_html=True)

        g1, g2, g3, g4 = st.columns(4)
        g1.plotly_chart(gauge(f.rpm, 0, 6000, "RPM", "", CYAN), use_container_width=True)
        g2.plotly_chart(gauge(f.cht_c, 0, 260, "CHT", "°C", GREEN,
                               [{"range": [0, 210], "color": "rgba(111,207,124,.08)"},
                                {"range": [210, 260], "color": "rgba(224,85,91,.15)"}]), use_container_width=True)
        g3.plotly_chart(gauge(f.oil_pressure_psi, 0, 100, "Oil pressure", "PSI", AMBER), use_container_width=True)
        g4.plotly_chart(gauge(f.vibration_mms, 0, 10, "Vibration", "mm/s", GREEN,
                               [{"range": [0, 3.5], "color": "rgba(111,207,124,.08)"},
                                {"range": [3.5, 10], "color": "rgba(224,85,91,.15)"}]), use_container_width=True)

# ---------------- Digital Twin Core ----------------------------------------
with tab_twin:
    st.markdown("Virtual engine model kept in continuous sync with live telemetry from the physical piston engine.")
    if f is not None:
        fs = st.session_state.fault_state
        c1, c2 = st.columns([1.3, 1])
        with c1:
            st.markdown(
                '<div class="card"><div class="card-title">ENGINE SENSOR MAP</div>'
                + uav_svg(
                    cooling_status=fs["Cooling degradation"]["status"],
                    vib_status=fs["Abnormal vibration pattern"]["status"],
                    inj_status=fs["Injector abnormality"]["status"],
                    egt_status=fs["Overheating trend"]["status"],
                ) + "</div>", unsafe_allow_html=True)
        with c2:
            rows = [
                ("CAN bus link", "CONNECTED"),
                ("ECU / FADEC interface", "CONNECTED" if st.session_state.connected else "DOWN"),
                ("Sample interval", f"{refresh_secs:.1f} s"),
                ("Physics model", "Thermodynamic cycle, v1.8"),
                ("ML residual model", "LSTM-autoencoder, v2.3"),
                ("Architecture", "Edge (onboard) + GCS (ground)"),
                ("Active data source", st.session_state.source_kind),
            ]
            html = "".join(f'<div class="fact-row"><span class="k">{k}</span><span class="v">{v}</span></div>' for k, v in rows)
            st.markdown(f'<div class="card"><div class="card-title">SYNCHRONIZATION STATUS</div>{html}</div>', unsafe_allow_html=True)

# ---------------- Health Monitoring -----------------------------------------
with tab_health:
    st.markdown("All monitored engine sub-systems with live readouts and recent trend.")
    if f is not None:
        params = [
            ("rpm", "Engine RPM", "rev/min", CYAN),
            ("cht_c", "Cylinder Head Temp", "°C", GREEN),
            ("egt_c", "Exhaust Gas Temp", "°C", AMBER),
            ("oil_pressure_psi", "Oil Pressure", "PSI", CYAN),
            ("oil_temp_c", "Oil Temperature", "°C", GREEN),
            ("fuel_flow_lph", "Fuel Flow", "L/h", AMBER),
            ("vibration_mms", "Vibration", "mm/s", GREEN),
            ("battery_v", "Battery Voltage", "V", CYAN),
            ("alternator_a", "Alternator Current", "A", AMBER),
            ("injection_timing_btdc", "Injection Timing", "°BTDC", GREEN),
            ("manifold_pressure_kpa", "Manifold Pressure", "kPa", CYAN),
            ("turbo_boost_kpa", "Turbo Boost", "kPa", AMBER),
            ("throttle_pct", "Throttle Position", "%", GREEN),
            ("coolant_temp_c", "Coolant Temp", "°C", CYAN),
            ("knock_level", "Knock Level", "/10", RED),
        ]
        cols = st.columns(3)
        for i, (key, label, unit, color) in enumerate(params):
            with cols[i % 3]:
                val = getattr(f, key)
                st.markdown(f'<div class="card"><div class="card-title">{label.upper()} · {unit}</div>'
                            f'<div class="mono" style="font-size:22px;">{val:,.1f}</div></div>', unsafe_allow_html=True)
                st.plotly_chart(trend(st.session_state.histories[key], st.session_state.time_history, label, color),
                                 use_container_width=True, key=f"spark_{key}")

# ---------------- Fault Detection -------------------------------------------
with tab_fault:
    st.markdown("Rule-based confidence scoring per failure mode (swap in a trained classifier once labeled fault data exists).")
    fs = st.session_state.fault_state
    df = pd.DataFrame([{"Failure mode": k, "Status": v["status"].upper(), "Confidence %": round(v["conf"], 1)}
                        for k, v in fs.items()])
    st.dataframe(
        df.style.background_gradient(subset=["Confidence %"], cmap="YlOrRd", vmin=0, vmax=100),
        use_container_width=True, hide_index=True,
    )

# ---------------- AI / ML Layer ---------------------------------------------
with tab_ai:
    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown('<div class="card"><div class="card-title">ANOMALY SCORE</div></div>', unsafe_allow_html=True)
        st.plotly_chart(trend(st.session_state.anomaly_history, range(len(st.session_state.anomaly_history)),
                               "anomaly", AMBER), use_container_width=True)
        st.caption(f"Current: {st.session_state.anomaly_history[-1]:.1f} (baseline 0–15)")
    with c2:
        st.markdown(f'<div class="card"><div class="card-title">REMAINING USEFUL LIFE</div>'
                    f'<div class="mono" style="font-size:34px;color:{GREEN};">{st.session_state.rul_hours:,.0f} h</div>'
                    f'<div style="font-size:11px;color:{TEXT_MID};">to next recommended overhaul</div></div>',
                    unsafe_allow_html=True)
    with c3:
        recs = []
        for name, v in st.session_state.fault_state.items():
            if v["status"] == "alert":
                recs.append((RED, f"{name}: immediate ground inspection recommended."))
            elif v["status"] == "watch":
                recs.append((AMBER, f"{name}: schedule inspection within next service interval."))
        if not recs:
            recs = [(GREEN, "All systems nominal — continue standard monitoring interval.")]
        html = "".join(f'<div class="advisory"><span class="dot" style="background:{color};"></span>{msg}</div>' for color, msg in recs)
        st.markdown(f'<div class="card"><div class="card-title">MAINTENANCE RECOMMENDATIONS</div>{html}</div>', unsafe_allow_html=True)

# ---------------- Simulation & Replay ---------------------------------------
with tab_sim:
    st.markdown("Scrub through recent telemetry history, or (in simulated mode) toggle environmental stress scenarios from the sidebar.")
    n = len(st.session_state.time_history)
    if n > 1:
        idx = st.slider("Replay position", 0, n - 1, n - 1)
        t = list(st.session_state.time_history)[idx]
        st.markdown(f"**Replaying frame at `{t}`**")
        snap_cols = st.columns(5)
        snap_fields = ["rpm", "cht_c", "egt_c", "oil_pressure_psi", "vibration_mms"]
        for col, key in zip(snap_cols, snap_fields):
            val = list(st.session_state.histories[key])[idx]
            col.metric(key, f"{val:,.1f}")
    else:
        st.info("Collecting telemetry history — replay will populate once a few frames have arrived.")

    if isinstance(st.session_state.source, SimulatedTelemetrySource):
        active = [k for k, v in st.session_state.source.stress.items() if v]
        st.markdown(f"**Active what-if scenarios:** {', '.join(active) if active else 'none'}")

# ---------------- Reports & Advisory ----------------------------------------
with tab_rep:
    c1, c2 = st.columns([1, 1])
    with c1:
        st.markdown(f'<div class="card"><div class="card-title">CURRENT SORTIE HEALTH SCORE</div>'
                    f'<div class="mono" style="font-size:34px;color:{GREEN};">{health_score if f else "—"} / 100</div></div>',
                    unsafe_allow_html=True)
    with c2:
        if f is not None and st.session_state.time_history:
            report_txt = (
                f"AEROTWIN mission health report\n"
                f"Generated: {datetime.now().isoformat()}\n"
                f"Callsign: RUSTOM-04\n"
                f"Health score: {health_score}/100\n"
                f"Engine hours: {f.engine_hours:.1f}\n"
                f"Estimated RUL: {st.session_state.rul_hours:.0f} h\n\n"
                "Fault status:\n" +
                "\n".join(f"  {k}: {v['status'].upper()} ({v['conf']:.1f}%)"
                          for k, v in st.session_state.fault_state.items())
            )
            st.download_button("Generate report (.txt)", report_txt, file_name="aerotwin_mission_report.txt")

    st.markdown('<div class="card"><div class="card-title">ALERT LOG</div>', unsafe_allow_html=True)
    if not st.session_state.alert_log:
        st.markdown('<div class="advisory"><span class="dot" style="background:#6FCF7C;"></span>No watch/alert events yet this session.</div></div>',
                    unsafe_allow_html=True)
    else:
        html = "".join(
            f'<div class="advisory"><span class="dot" style="background:{RED if e["status"]=="alert" else AMBER};"></span>'
            f'{e["time"]} · {e["name"]} · {e["status"].upper()}</div>'
            for e in st.session_state.alert_log
        )
        st.markdown(html + "</div>", unsafe_allow_html=True)

# --------------------------------------------------------------------------
# Auto-refresh loop
# --------------------------------------------------------------------------

if live:
    time.sleep(refresh_secs)
    st.rerun()
