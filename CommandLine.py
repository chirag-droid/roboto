import json
import time
import shlex
from dataclasses import dataclass
from typing import List, Dict, Optional

from scservo_sdk.port_handler import PortHandler
from scservo_sdk.sms_sts import sms_sts
from scservo_sdk.scscl import scscl
from scservo_sdk.scservo_def import *


# ----------------------------
# Config
# ----------------------------
@dataclass
class AppConfig:
    port: str = "/dev/ttyUSB0"
    baud: int = 1000000
    model: str = "sms"  # "sms" or "scs"
    motor_ids: List[int] = None
    home_pos: int = 2048
    speed: int = 1500
    acc: int = 50
    wrap_range: int = 4096
    poll_delay_ms: int = 150

    @staticmethod
    def load(path: str) -> "AppConfig":
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)

        cfg = AppConfig()
        cfg.port = d.get("port", cfg.port)
        cfg.baud = int(d.get("baud", cfg.baud))
        cfg.model = str(d.get("model", cfg.model)).lower()
        cfg.motor_ids = list(d.get("motor_ids", [1, 2, 5, 8, 10, 15, 17]))
        cfg.home_pos = int(d.get("home_pos", cfg.home_pos)) % 4096
        cfg.speed = int(d.get("speed", cfg.speed))
        cfg.acc = int(d.get("acc", cfg.acc))
        cfg.wrap_range = int(d.get("wrap_range", cfg.wrap_range))
        cfg.poll_delay_ms = int(d.get("poll_delay_ms", cfg.poll_delay_ms))

        # basic validation
        for sid in cfg.motor_ids:
            if not (0 <= int(sid) <= 253):
                raise ValueError(f"Invalid motor id {sid}. Must be 0..253")
        if cfg.model not in ("sms", "scs"):
            raise ValueError("model must be 'sms' or 'scs'")
        if cfg.wrap_range <= 0:
            raise ValueError("wrap_range must be > 0")

        return cfg


# ----------------------------
# Servo Controller
# ----------------------------
class ServoController:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self.portHandler = None
        self.servo = None
        self.connected = False

        # Wrap/turn counting (software-side)
        self.turns: Dict[int, int] = {sid: 0 for sid in cfg.motor_ids}

    def connect(self):
        self.portHandler = PortHandler(self.cfg.port)
        if not self.portHandler.setBaudRate(self.cfg.baud):
            raise RuntimeError(f"Failed to open {self.cfg.port} at baud {self.cfg.baud}")
        self.servo = sms_sts(self.portHandler) if self.cfg.model == "sms" else scscl(self.portHandler)
        self.connected = True

    def close(self):
        try:
            if self.portHandler:
                self.portHandler.closePort()
        except Exception:
            pass
        self.connected = False

    def ping(self, sid: int) -> bool:
        res, err = self.servo.ping(sid)
        return res == COMM_SUCCESS

    def torque(self, sid: int, enable: bool) -> bool:
        res, err = self.servo.write1ByteTxRx(sid, 40, 1 if enable else 0)
        return res == COMM_SUCCESS

    def read_pos_speed(self, sid: int):
        # returns pos, speed, res, err
        return self.servo.ReadPosSpeed(sid)

    def move_pos(self, sid: int, pos: int) -> bool:
        if not self.connected:
            return False
        pos = int(pos) % self.cfg.wrap_range
        self.torque(sid, True)

        if isinstance(self.servo, sms_sts):
            self.servo.WritePosEx(sid, pos, self.cfg.speed, self.cfg.acc)
        else:
            self.servo.WritePos(sid, pos, 0, self.cfg.speed)
        return True

    def rotate_wrap(self, sid: int, angle_deg: float, direction: str) -> Optional[int]:
        """
        Rotate relative by angle_deg with wrap (0..wrap_range-1) and update turns counter.
        Returns the target position if successful else None.
        """
        pos, speed, res, err = self.read_pos_speed(sid)
        if res != COMM_SUCCESS:
            return None

        steps = int((angle_deg / 360.0) * (self.cfg.wrap_range - 1))
        if steps < 0:
            steps = -steps
            direction = "CCW" if direction.upper() == "CW" else "CW"

        if direction.upper() == "CW":
            raw = pos + steps
            if raw >= self.cfg.wrap_range:
                wraps = raw // self.cfg.wrap_range
                self.turns[sid] = self.turns.get(sid, 0) + wraps
            target = raw % self.cfg.wrap_range
        else:
            raw = pos - steps
            if raw < 0:
                wraps = (-raw + self.cfg.wrap_range - 1) // self.cfg.wrap_range
                self.turns[sid] = self.turns.get(sid, 0) - wraps
            target = raw % self.cfg.wrap_range

        self.move_pos(sid, target)
        return target


# ----------------------------
# CLI Shell
# ----------------------------
HELP_TEXT = """
Commands (friendly):

  help
  info                       Show loaded config + all motor IDs
  list                       List motors with ping + current pos + turns
  select all                 Select all motors
  select none                Clear selection
  select 1 5 17              Select specific motor IDs (space separated)
  add 10 15                  Add motors to selection
  remove 5                   Remove motors from selection
  selected                   Show current selection

  ping                        Ping selected motors
  pos                         Print position for selected motors
  torque on|off               Torque ON/OFF for selected motors

  home                        Move selected motors to HOME position
  move <pos>                  Move selected motors to absolute position (0..4095)
  rotate cw <deg>             Rotate selected motors CW by degrees (wrap enabled)
  rotate ccw <deg>            Rotate selected motors CCW by degrees (wrap enabled)

  watch [ms]                  Repeatedly print selected motors pos every ms (default from config). Ctrl+C to stop
  reset_turns                 Reset turns counter for selected motors

  exit / quit

Examples:
  select 1 2 5
  home
  move 3000
  rotate cw 90
  torque off
  watch 200
""".strip()


class ServoShell:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self.ctrl = ServoController(cfg)
        self.selection: List[int] = list(cfg.motor_ids)  # default select all

    def _valid_ids(self, ids: List[int]) -> List[int]:
        allowed = set(self.cfg.motor_ids)
        out = []
        for sid in ids:
            if sid in allowed:
                out.append(sid)
            else:
                print(f"⚠️  ID {sid} not in config motor_ids, skipping")
        return out

    def _print_positions(self, ids: List[int]):
        for sid in ids:
            try:
                pos, spd, res, err = self.ctrl.read_pos_speed(sid)
                if res == COMM_SUCCESS:
                    print(f"ID {sid:>3} | pos={pos:>4} | speed={spd:>5} | turns={self.ctrl.turns.get(sid, 0)}")
                else:
                    print(f"ID {sid:>3} | pos=NA   | turns={self.ctrl.turns.get(sid, 0)}")
            except Exception:
                print(f"ID {sid:>3} | pos=NA   | turns={self.ctrl.turns.get(sid, 0)}")

    def start(self):
        print("=== SCServo Shell (STM32MP2) ===")
        print(f"Config: port={self.cfg.port} baud={self.cfg.baud} model={self.cfg.model}")
        print(f"Motors: {self.cfg.motor_ids}")
        print("Type 'help' for commands.\n")

        self.ctrl.connect()
        try:
            while True:
                try:
                    line = input("servo> ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    break

                if not line:
                    continue

                try:
                    args = shlex.split(line)
                except ValueError as e:
                    print(f"❌ Parse error: {e}")
                    continue

                cmd = args[0].lower()
                rest = args[1:]

                if cmd in ("exit", "quit"):
                    break
                elif cmd == "help":
                    print(HELP_TEXT)

                elif cmd == "info":
                    print(f"port={self.cfg.port}, baud={self.cfg.baud}, model={self.cfg.model}")
                    print(f"motor_ids={self.cfg.motor_ids}")
                    print(f"home_pos={self.cfg.home_pos}, speed={self.cfg.speed}, acc={self.cfg.acc}, wrap_range={self.cfg.wrap_range}")
                    print(f"poll_delay_ms={self.cfg.poll_delay_ms}")

                elif cmd == "selected":
                    print(f"Selected: {self.selection}")

                elif cmd == "list":
                    for sid in self.cfg.motor_ids:
                        ok = self.ctrl.ping(sid)
                        pos_str = "NA"
                        try:
                            pos, spd, res, err = self.ctrl.read_pos_speed(sid)
                            if res == COMM_SUCCESS:
                                pos_str = str(pos)
                        except Exception:
                            pass
                        print(f"ID {sid:>3} | ping={'OK' if ok else 'NO'} | pos={pos_str:>4} | turns={self.ctrl.turns.get(sid, 0)}")

                elif cmd == "select":
                    if not rest:
                        print("Usage: select all|none|<ids...>")
                        continue
                    sub = rest[0].lower()
                    if sub == "all":
                        self.selection = list(self.cfg.motor_ids)
                        print("✅ Selected all motors.")
                    elif sub == "none":
                        self.selection = []
                        print("✅ Selection cleared.")
                    else:
                        try:
                            ids = [int(x) for x in rest]
                        except ValueError:
                            print("❌ IDs must be integers.")
                            continue
                        self.selection = self._valid_ids(ids)
                        print(f"✅ Selected: {self.selection}")

                elif cmd == "add":
                    if not rest:
                        print("Usage: add <ids...>")
                        continue
                    try:
                        ids = [int(x) for x in rest]
                    except ValueError:
                        print("❌ IDs must be integers.")
                        continue
                    ids = self._valid_ids(ids)
                    s = set(self.selection)
                    for i in ids:
                        s.add(i)
                    self.selection = sorted(s, key=lambda x: self.cfg.motor_ids.index(x))
                    print(f"✅ Selected: {self.selection}")

                elif cmd == "remove":
                    if not rest:
                        print("Usage: remove <ids...>")
                        continue
                    try:
                        ids = {int(x) for x in rest}
                    except ValueError:
                        print("❌ IDs must be integers.")
                        continue
                    self.selection = [x for x in self.selection if x not in ids]
                    print(f"✅ Selected: {self.selection}")

                elif cmd == "ping":
                    if not self.selection:
                        print("⚠️  No motors selected.")
                        continue
                    for sid in self.selection:
                        ok = self.ctrl.ping(sid)
                        print(f"ID {sid:>3}: {'OK' if ok else 'NO'}")

                elif cmd == "pos":
                    if not self.selection:
                        print("⚠️  No motors selected.")
                        continue
                    self._print_positions(self.selection)

                elif cmd == "torque":
                    if not rest or rest[0].lower() not in ("on", "off"):
                        print("Usage: torque on|off")
                        continue
                    if not self.selection:
                        print("⚠️  No motors selected.")
                        continue
                    enable = rest[0].lower() == "on"
                    okc = 0
                    for sid in self.selection:
                        if self.ctrl.torque(sid, enable):
                            okc += 1
                    print(f"✅ Torque {'ON' if enable else 'OFF'}: {okc}/{len(self.selection)} success")
                    self._print_positions(self.selection)

                elif cmd == "home":
                    if not self.selection:
                        print("⚠️  No motors selected.")
                        continue
                    for sid in self.selection:
                        self.ctrl.move_pos(sid, self.cfg.home_pos)
                    time.sleep(self.cfg.poll_delay_ms / 1000.0)
                    print(f"✅ Home done (pos={self.cfg.home_pos}). Current positions:")
                    self._print_positions(self.selection)

                elif cmd == "move":
                    if not rest:
                        print("Usage: move <pos>")
                        continue
                    if not self.selection:
                        print("⚠️  No motors selected.")
                        continue
                    try:
                        pos = int(rest[0])
                    except ValueError:
                        print("❌ pos must be integer (0..4095)")
                        continue
                    for sid in self.selection:
                        self.ctrl.move_pos(sid, pos)
                    time.sleep(self.cfg.poll_delay_ms / 1000.0)
                    print(f"✅ Move done (pos={pos % self.cfg.wrap_range}). Current positions:")
                    self._print_positions(self.selection)

                elif cmd == "rotate":
                    if len(rest) != 2 or rest[0].lower() not in ("cw", "ccw"):
                        print("Usage: rotate cw|ccw <deg>")
                        continue
                    if not self.selection:
                        print("⚠️  No motors selected.")
                        continue
                    direction = rest[0].upper()
                    try:
                        deg = float(rest[1])
                    except ValueError:
                        print("❌ deg must be a number")
                        continue

                    for sid in self.selection:
                        target = self.ctrl.rotate_wrap(sid, deg, direction)
                        if target is None:
                            print(f"ID {sid}: rotate failed (no response)")
                    time.sleep(self.cfg.poll_delay_ms / 1000.0)
                    print(f"✅ Rotate {direction} {deg}deg done. Current positions:")
                    self._print_positions(self.selection)

                elif cmd == "watch":
                    ms = self.cfg.poll_delay_ms
                    if rest:
                        try:
                            ms = int(rest[0])
                        except ValueError:
                            print("❌ watch argument must be ms integer")
                            continue
                    if not self.selection:
                        print("⚠️  No motors selected.")
                        continue
                    print("Watching... Press Ctrl+C to stop.")
                    try:
                        while True:
                            self._print_positions(self.selection)
                            time.sleep(ms / 1000.0)
                    except KeyboardInterrupt:
                        print("\nStopped watching.")

                elif cmd == "reset_turns":
                    if not self.selection:
                        print("⚠️  No motors selected.")
                        continue
                    for sid in self.selection:
                        self.ctrl.turns[sid] = 0
                    print("✅ Turns reset for selected motors.")
                    self._print_positions(self.selection)

                else:
                    print("Unknown command. Type 'help'.")

        finally:
            self.ctrl.close()


def main():
    import argparse
    ap = argparse.ArgumentParser(description="SCServo interactive shell using JSON config (STM32MP2 friendly)")
    ap.add_argument("--config", default="servo_config.json", help="Path to config json file")
    args = ap.parse_args()

    cfg = AppConfig.load(args.config)
    shell = ServoShell(cfg)
    shell.start()


if __name__ == "__main__":
    main()