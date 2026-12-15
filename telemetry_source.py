"""
telemetry_source.py
--------------------
Pluggable telemetry ingestion layer for the Aero Piston Engine Digital Twin.

The dashboard (app.py) only ever talks to a `TelemetrySource`. Swap which
concrete class it's given — from the sidebar, or in code — to point it at:

  * SimulatedTelemetrySource   -> built-in generator, no hardware needed.
  * MAVLinkTelemetrySource     -> a real MAVLink-speaking flight controller
                                   / GCS radio link (e.g. Pixhawk-class
                                   autopilot, or DRDO's own GCS bridge).
  * SerialJSONTelemetrySource  -> simplest real-hardware path: an onboard
                                   logger or CAN-to-serial bridge emitting
                                   one JSON object per line.

Both real-hardware classes are templates. The field mapping (which MAVLink
message carries which engine parameter, or what the JSON schema looks like)
depends entirely on how the actual ECU/FADEC-to-telemetry bridge is wired on
the airframe -- fill those parts in once that link is available. This is a
good split of work: dashboard + data model here, protocol wiring on your
end.
"""

from __future__ import annotations

import abc
import json
import random
import time
from dataclasses import dataclass, fields
from typing import Dict, Optional


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------

@dataclass
class EngineFrame:
    """One synchronized snapshot of engine + airframe telemetry."""

    timestamp: float

    # --- core engine parameters (from the SIH problem statement) ---------
    rpm: float
    cht_c: float                    # cylinder head temperature
    egt_c: float                    # exhaust gas temperature
    oil_pressure_psi: float
    oil_temp_c: float
    fuel_flow_lph: float
    vibration_mms: float
    battery_v: float
    alternator_a: float
    injection_timing_btdc: float    # degrees before top dead center

    # --- extended parameters (added for richer diagnostics) --------------
    manifold_pressure_kpa: float
    turbo_boost_kpa: float
    throttle_pct: float
    coolant_temp_c: float
    knock_level: float              # relative knock-sensor amplitude, 0-10
    engine_hours: float             # cumulative airframe engine hours

    # --- airframe / environment ------------------------------------------
    altitude_ft: float
    airspeed_kt: float
    ambient_temp_c: float
    ambient_pressure_hpa: float
    gps_lat: float
    gps_lon: float
    link_rssi_dbm: float

    def as_dict(self) -> Dict:
        return self.__dict__.copy()


FRAME_FIELDS = [f.name for f in fields(EngineFrame)]


def _dict_to_frame(data: Dict, defaults: Dict) -> EngineFrame:
    """Fill any missing fields from `defaults` so partial real-world
    packets (e.g. one MAVLink message at a time) still produce a valid
    frame the dashboard can render."""
    merged = {**defaults, **data}
    merged.setdefault("timestamp", time.time())
    return EngineFrame(**{k: merged.get(k, 0) for k in FRAME_FIELDS})


# --------------------------------------------------------------------------
# Interface
# --------------------------------------------------------------------------

class TelemetrySource(abc.ABC):
    """Every backend the dashboard can read from implements this."""

    @abc.abstractmethod
    def connect(self) -> None:
        """Open the link. Raise on failure so the UI can show a clear error."""

    @abc.abstractmethod
    def read(self) -> Optional[EngineFrame]:
        """Return the latest available frame, or None if nothing new yet."""

    def close(self) -> None:
        pass


# --------------------------------------------------------------------------
# 1. Simulated source -- default, used for the demo / SIH internal round
# --------------------------------------------------------------------------

class SimulatedTelemetrySource(TelemetrySource):
    """Realistic random-walk generator so the dashboard is fully demoable
    before any real link exists. Also supports injecting 'stress' flags
    (high altitude, hot weather, rapid throttle, endurance) to show how
    the fault/AI layers react -- this is the same what-if idea as the
    Simulation & Replay tab."""

    def __init__(self, seed: Optional[int] = None):
        self._rng = random.Random(seed)
        self._state: Dict[str, float] = dict(
            rpm=3200, cht_c=185, egt_c=640, oil_pressure_psi=56, oil_temp_c=96,
            fuel_flow_lph=18, vibration_mms=1.2, battery_v=27.5, alternator_a=18,
            injection_timing_btdc=12, manifold_pressure_kpa=95, turbo_boost_kpa=28,
            throttle_pct=68, coolant_temp_c=88, knock_level=2, engine_hours=812.4,
            altitude_ft=18400, airspeed_kt=142, ambient_temp_c=-8,
            ambient_pressure_hpa=505, gps_lat=15.3647, gps_lon=75.1240,
            link_rssi_dbm=-62,
        )
        self.stress = {"alt": False, "hot": False, "throttle": False, "endurance": False}

    def connect(self) -> None:
        pass  # nothing external to open

    def _walk(self, key, noise, lo, hi, mult=1.0):
        v = self._state[key] * mult + self._rng.uniform(-noise, noise)
        v = max(lo, min(hi, v))
        self._state[key] = v
        return v

    def read(self) -> EngineFrame:
        s, rng = self._state, self._rng
        alt_m = 1.12 if self.stress["alt"] else 1.0
        hot_m = 1.10 if self.stress["hot"] else 1.0
        thr_m = 1.28 if self.stress["throttle"] else 1.0
        end_m = 1.08 if self.stress["endurance"] else 1.0

        s["engine_hours"] += 1 / 1200  # ~3s per tick at typical refresh
        frame = EngineFrame(
            timestamp=time.time(),
            rpm=self._walk("rpm", 60, 600, 6000),
            cht_c=self._walk("cht_c", 3, 80, 260, hot_m),
            egt_c=self._walk("egt_c", 10, 300, 900, alt_m),
            oil_pressure_psi=self._walk("oil_pressure_psi", 1.5, 10, 100, 1 / end_m),
            oil_temp_c=self._walk("oil_temp_c", 2, 40, 150, hot_m),
            fuel_flow_lph=self._walk("fuel_flow_lph", 0.8, 2, 40),
            vibration_mms=self._walk("vibration_mms", 0.25, 0.2, 10, thr_m),
            battery_v=self._walk("battery_v", 0.2, 18, 30),
            alternator_a=self._walk("alternator_a", 1.2, 0, 40),
            injection_timing_btdc=self._walk("injection_timing_btdc", 0.6, -5, 25),
            manifold_pressure_kpa=self._walk("manifold_pressure_kpa", 2, 40, 130),
            turbo_boost_kpa=self._walk("turbo_boost_kpa", 1.5, 0, 60),
            throttle_pct=self._walk("throttle_pct", 4, 0, 100),
            coolant_temp_c=self._walk("coolant_temp_c", 2, 40, 130, hot_m),
            knock_level=self._walk("knock_level", 0.4, 0, 10, thr_m),
            engine_hours=s["engine_hours"],
            altitude_ft=self._walk("altitude_ft", 40, 0, 30000),
            airspeed_kt=self._walk("airspeed_kt", 2, 0, 220),
            ambient_temp_c=self._walk("ambient_temp_c", 0.5, -60, 45),
            ambient_pressure_hpa=self._walk("ambient_pressure_hpa", 1, 150, 1050),
            gps_lat=s["gps_lat"] + rng.uniform(-0.0004, 0.0004),
            gps_lon=s["gps_lon"] + rng.uniform(-0.0004, 0.0004),
            link_rssi_dbm=self._walk("link_rssi_dbm", 1.5, -100, -40),
        )
        s["gps_lat"], s["gps_lon"] = frame.gps_lat, frame.gps_lon
        return frame


# --------------------------------------------------------------------------
# 2. MAVLink source -- template for a real flight-controller / GCS link
# --------------------------------------------------------------------------

class MAVLinkTelemetrySource(TelemetrySource):
    """Reads telemetry off a real MAVLink connection.

    TODO before flight-test use:
      1. Set `connection_string` to the real link, e.g.:
         - "udp:0.0.0.0:14550"       (GCS listening for UDP telemetry)
         - "/dev/ttyUSB0,57600"      (serial radio telemetry)
      2. Confirm which MAVLink messages actually carry engine data on this
         airframe. Stock MAVLink covers airspeed/altitude/battery well
         (VFR_HUD, SYS_STATUS) but RPM/CHT/EGT/oil/vibration usually need
         either a custom message from the ECU bridge, or MAVLink's generic
         NAMED_VALUE_FLOAT messages -- map those to EngineFrame fields
         below once you know the field names DRDO's bridge sends.
    """

    def __init__(self, connection_string: str = "udp:0.0.0.0:14550"):
        self.connection_string = connection_string
        self._mav = None
        self._latest: Dict[str, float] = {}
        self._defaults = SimulatedTelemetrySource()._state

    def connect(self) -> None:
        try:
            from pymavlink import mavutil
        except ImportError as e:
            raise RuntimeError(
                "pymavlink is not installed. Run: pip install pymavlink"
            ) from e
        self._mav = mavutil.mavlink_connection(self.connection_string)
        self._mav.wait_heartbeat(timeout=10)

    def read(self) -> Optional[EngineFrame]:
        if self._mav is None:
            raise RuntimeError("call connect() first")
        msg = self._mav.recv_match(blocking=False)
        if msg is None:
            return None
        mtype = msg.get_type()

        if mtype == "VFR_HUD":
            self._latest["airspeed_kt"] = msg.airspeed * 1.94384
            self._latest["altitude_ft"] = msg.alt * 3.28084
            self._latest["throttle_pct"] = msg.throttle
        elif mtype == "SYS_STATUS":
            self._latest["battery_v"] = msg.voltage_battery / 1000.0
            self._latest["alternator_a"] = msg.current_battery / 100.0
        elif mtype == "SCALED_PRESSURE":
            self._latest["manifold_pressure_kpa"] = msg.press_abs
            self._latest["ambient_temp_c"] = msg.temperature / 100.0
        elif mtype == "GLOBAL_POSITION_INT":
            self._latest["gps_lat"] = msg.lat / 1e7
            self._latest["gps_lon"] = msg.lon / 1e7
        elif mtype == "NAMED_VALUE_FLOAT":
            # Generic channel -- map custom engine values sent this way,
            # e.g. name == b"CHT" -> cht_c, name == b"EGT" -> egt_c, etc.
            name = msg.name.decode() if isinstance(msg.name, bytes) else msg.name
            field_map = {
                "RPM": "rpm", "CHT": "cht_c", "EGT": "egt_c",
                "OILP": "oil_pressure_psi", "OILT": "oil_temp_c",
                "VIB": "vibration_mms", "FUELFLOW": "fuel_flow_lph",
            }
            if name in field_map:
                self._latest[field_map[name]] = msg.value

        if len(self._latest) < 5:
            return None  # wait until enough fields have arrived
        return _dict_to_frame(self._latest, self._defaults)


# --------------------------------------------------------------------------
# 3. Serial / JSON source -- simplest real-hardware fallback
# --------------------------------------------------------------------------

class SerialJSONTelemetrySource(TelemetrySource):
    """For an onboard logger, CAN-to-serial bridge, or ground radio modem
    that emits one JSON object per line, e.g.:

        {"rpm": 3180, "cht_c": 191, "egt_c": 655, "oil_pressure_psi": 54}\\n

    Any subset of EngineFrame fields is fine -- missing ones fall back to
    sane defaults so the dashboard still renders.
    """

    def __init__(self, port: str = "/dev/ttyUSB0", baud: int = 115200):
        self.port = port
        self.baud = baud
        self._ser = None
        self._defaults = SimulatedTelemetrySource()._state

    def connect(self) -> None:
        try:
            import serial
        except ImportError as e:
            raise RuntimeError(
                "pyserial is not installed. Run: pip install pyserial"
            ) from e
        self._ser = serial.Serial(self.port, self.baud, timeout=0.2)

    def read(self) -> Optional[EngineFrame]:
        if self._ser is None:
            raise RuntimeError("call connect() first")
        line = self._ser.readline().decode("utf-8", errors="ignore").strip()
        if not line:
            return None
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            return None
        return _dict_to_frame(data, self._defaults)
