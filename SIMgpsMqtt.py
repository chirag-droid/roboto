#!/usr/bin/env python3
import time
import json
import serial
import pynmea2

# =============================
# CONFIG
# =============================
AT_PORT = 'COM26'#"/dev/ttyUSB1"         # SIM7600 AT port
AT_BAUD = 115200

GPS_PORT = 'COM19'#"/dev/ttyUSB3"        # SIM7600 NMEA port (change if needed)
GPS_BAUD = 115200

APN = "internet"                 # change if needed: jionet / airtelgprs.com / www

MQTT_HOST = "bioroles.in"
MQTT_PORT = 1883
MQTT_CLIENT_ID = "stm32mp2_gps_01"

MQTT_TOPIC = "devices/gps"       # change as you want
PUBLISH_INTERVAL_SEC = 2


# =============================
# AT UTIL
# =============================
def at_cmd(ser: serial.Serial, cmd: str, wait: float = 0.5) -> str:
    """
    Send AT command and read response safely.
    """
    ser.reset_input_buffer()
    ser.write((cmd + "\r\n").encode())
    ser.flush()
    time.sleep(wait)

    # Read for up to ~2s total
    resp = b""
    t0 = time.time()
    while time.time() - t0 < 2.0:
        n = ser.in_waiting
        if n:
            resp += ser.read(n)
        else:
            time.sleep(0.05)

    return resp.decode(errors="ignore")


def at_expect_ok(ser: serial.Serial, cmd: str, wait: float = 0.7) -> bool:
    r = at_cmd(ser, cmd, wait)
    # print(">>", cmd); print("<<", r)
    return ("OK" in r) and ("ERROR" not in r)


# =============================
# SIM7600 NETWORK (minimal)
# =============================
def sim_net_up(ser: serial.Serial) -> None:
    # Basic
    at_expect_ok(ser, "AT", 0.3)
    at_expect_ok(ser, "ATE0", 0.3)

    # SIM + signal + registration
    print(at_cmd(ser, "AT+CPIN?", 0.5).strip())
    print(at_cmd(ser, "AT+CSQ", 0.5).strip())
    print(at_cmd(ser, "AT+CREG?", 0.5).strip())

    # APN and data
    at_expect_ok(ser, f'AT+CGDCONT=1,"IP","{APN}"', 0.5)
    at_expect_ok(ser, "AT+CGATT=1", 1.5)

    # Open network (some firmwares use NETOPEN; if it errors but still works, it’s okay)
    r = at_cmd(ser, "AT+NETOPEN", 3.0)
    if r.strip():
        print(r.strip())

    # Optional DNS (helps name resolution in some firmwares)
    at_expect_ok(ser, 'AT+CDNSCFG="8.8.8.8","8.8.4.4"', 0.5)


# =============================
# SIM7600 MQTT (CMQTT)
# =============================
def cmqtt_start(ser: serial.Serial) -> None:
    r = at_cmd(ser, "AT+CMQTTSTART", 2.0)
    # Some firmwares return ERROR if already started; that's OK.
    if r.strip():
        print(r.strip())


def cmqtt_stop(ser: serial.Serial) -> None:
    r = at_cmd(ser, "AT+CMQTTSTOP", 2.0)
    if r.strip():
        print(r.strip())


def cmqtt_connect(ser: serial.Serial) -> bool:
    """
    Create client, connect to broker.
    """
    # Release any old client (ignore errors)
    at_cmd(ser, "AT+CMQTTREL=0", 1.0)

    # Acquire client 0
    r = at_cmd(ser, f'AT+CMQTTACCQ=0,"{MQTT_CLIENT_ID}"', 1.0)
    # OK or already in use. Print for debug:
    if r.strip():
        print(r.strip())
    if "ERROR" in r:
        return False

    # Connect
    # URL format: tcp://host:port
    r = at_cmd(ser, f'AT+CMQTTCONNECT=0,"tcp://{MQTT_HOST}:{MQTT_PORT}",60,1', 5.0)
    if r.strip():
        print(r.strip())

    # Success is usually: OK + +CMQTTCONNECT: 0,0
    if "+CMQTTCONNECT: 0,0" in r or ("OK" in r and "ERROR" not in r):
        return True

    return False


def cmqtt_pub(ser: serial.Serial, topic: str, payload: str, qos: int = 0, retain: int = 0) -> bool:
    """
    Publish payload using CMQTTPUB sequence.
    """
    # Set topic length
    r = at_cmd(ser, f'AT+CMQTTTOPIC=0,{len(topic)}', 0.5)
    if ">" not in r:
        # some firmwares print ">" in a later read; wait a bit and read again
        time.sleep(0.2)
        r += ser.read_all().decode(errors="ignore")
    if ">" not in r:
        return False

    ser.write(topic.encode())
    ser.flush()
    time.sleep(0.2)
    _ = ser.read_all()

    # Set payload length
    r = at_cmd(ser, f'AT+CMQTTPAYLOAD=0,{len(payload)}', 0.5)
    if ">" not in r:
        time.sleep(0.2)
        r += ser.read_all().decode(errors="ignore")
    if ">" not in r:
        return False

    ser.write(payload.encode())
    ser.flush()
    time.sleep(0.2)
    _ = ser.read_all()

    # Publish
    r = at_cmd(ser, f"AT+CMQTTPUB=0,{qos},{retain}", 2.0)
    # Success is usually: OK + +CMQTTPUB: 0,0
    return ("+CMQTTPUB: 0,0" in r) or ("OK" in r and "ERROR" not in r)


# =============================
# GPS PARSE
# =============================
def extract_gps(nmea_line: str) -> dict | None:
    try:
        msg = pynmea2.parse(nmea_line)
    except Exception:
        return None

    data = {}

    if msg.sentence_type == "RMC":
        data["type"] = "RMC"
        data["fix"] = (getattr(msg, "status", "") == "A")
        data["lat"] = float(getattr(msg, "latitude", 0.0) or 0.0)
        data["lon"] = float(getattr(msg, "longitude", 0.0) or 0.0)
        spd = getattr(msg, "spd_over_grnd", None)
        data["speed_knots"] = float(spd) if spd not in (None, "") else None
        data["time"] = str(getattr(msg, "timestamp", "")) if getattr(msg, "timestamp", None) else None
        data["date"] = str(getattr(msg, "datestamp", "")) if getattr(msg, "datestamp", None) else None
        return data

    if msg.sentence_type == "GGA":
        data["type"] = "GGA"
        q = getattr(msg, "gps_qual", None)
        data["fix_quality"] = int(q) if q not in (None, "") else None
        data["lat"] = float(getattr(msg, "latitude", 0.0) or 0.0)
        data["lon"] = float(getattr(msg, "longitude", 0.0) or 0.0)
        s = getattr(msg, "num_sats", None)
        data["satellites"] = int(s) if s not in (None, "") else None
        alt = getattr(msg, "altitude", None)
        data["altitude_m"] = float(alt) if alt not in (None, "") else None
        return data

    return None


# =============================
# MAIN
# =============================
def main():
    print("GPS -> SIM7600 MQTT (AT+CMQTT...)")
    print("Broker:", MQTT_HOST, MQTT_PORT, "Topic:", MQTT_TOPIC)
    print("AT:", AT_PORT, "GPS:", GPS_PORT)

    with serial.Serial(AT_PORT, AT_BAUD, timeout=1) as at:
        # Bring up data
        sim_net_up(at)

        # Start MQTT engine
        cmqtt_start(at)

        # Connect MQTT (retry)
        for _ in range(5):
            if cmqtt_connect(at):
                print("✅ MQTT connected")
                break
            print("❌ MQTT connect failed, retrying...")
            time.sleep(2)
        else:
            print("❌ MQTT connect failed permanently")
            return

        # Read GPS and publish
        last_pub = 0
        with serial.Serial(GPS_PORT, GPS_BAUD, timeout=1) as gps:
            print("✅ Reading GPS NMEA...")

            while True:
                line = gps.readline().decode(errors="ignore").strip()
                if not line:
                    continue

                if not (line.startswith("$GN") or line.startswith("$GP")):
                    continue

                gps_data = extract_gps(line)
                if not gps_data:
                    continue

                now = time.time()
                if now - last_pub < PUBLISH_INTERVAL_SEC:
                    continue

                gps_data["ts"] = int(now)
                payload = json.dumps(gps_data, separators=(",", ":"))

                ok = cmqtt_pub(at, MQTT_TOPIC, payload, qos=0, retain=0)
                if ok:
                    print("MQTT TX:", payload)
                    last_pub = now
                else:
                    print("⚠ publish failed; reconnecting MQTT...")
                    # reconnect sequence
                    at_cmd(at, "AT+CMQTTDISC=0,60", 2.0)
                    at_cmd(at, "AT+CMQTTREL=0", 1.0)
                    time.sleep(1)
                    cmqtt_connect(at)


if __name__ == "__main__":
    main()