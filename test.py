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
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
        except FileNotFoundError:
            d = {}

        cfg = AppConfig()
        cfg.port = d.get("port", cfg.port)
        cfg.baud = int(d.get("baud", cfg.baud))
        cfg.model = str(d.get("model", cfg.model)).lower()
        # Updated default IDs to include Middle (3) and Pinky (11)
        cfg.motor_ids = list(d.get("motor_ids", [1, 2, 3, 5, 8, 10, 11, 15, 17]))
        cfg.home_pos = int(d.get("home_pos", cfg.home_pos)) % 4096
        cfg.speed = int(d.get("speed", cfg.speed))
        cfg.acc = int(d.get("acc", cfg.acc))
        cfg.wrap_range = int(d.get("wrap_range", cfg.wrap_range))
        cfg.poll_delay_ms = int(d.get("poll_delay_ms", cfg.poll_delay_ms))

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
  info                        Show loaded config + all motor IDs
  list                        List motors with ping + current pos + turns
  select all                  Select all motors
  select none                 Clear selection
  select 1 5 17               Select specific motor IDs (space separated)
  add 10 15                   Add motors to selection
  remove 5                    Remove motors from selection
  selected                    Show current selection

  ping                        Ping selected motors
  pos                         Print position for selected motors
  torque on|off               Torque ON/OFF for selected motors

  home                        Move selected motors to HOME position
  move <pos>                  Move selected motors to absolute position (0..4095)
  rotate cw <deg>             Rotate selected motors CW by degrees (wrap enabled)
  rotate ccw <deg>            Rotate selected motors CCW by degrees (wrap enabled)

  watch [ms]                  Repeatedly print selected motors pos every ms. Ctrl+C to stop
  reset_turns                 Reset turns counter for selected motors

  grip                        Execute the can-lift sequence (Thumb -> Index -> Mid/Ring -> Pinky)

  exit / quit
""".strip()


class ServoShell:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self.ctrl = ServoController(cfg)
        self.selection: List[int] = list(cfg.motor_ids)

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

    def do_grip_sequence(self):
        """Automated can lifting sequence"""
        print("🤖 Starting Grip Sequence...")
        
        # 1. Thumb Move
        print("-> Rotating Thumb (ID 1) 33.2° ACW...")
        self.ctrl.rotate_wrap(1, 33.2, "CCW")
        print("   Waiting 5 seconds for contact...")
        time.sleep(5)

        # 2. Index Move
        print("-> Rotating Index (ID 15) 34° ACW...")
        self.ctrl.rotate_wrap(15, 34, "CCW")
        print("   Waiting 1 second...")
        time.sleep(1)

        # 3. Middle and Ring Simultaneously
        print("-> Rotating Middle (ID 3) and Ring (ID 5) simultaneously...")
        self.ctrl.rotate_wrap(3, 38, "CCW")
        self.ctrl.rotate_wrap(5, 36.7, "CCW")
        print("   Waiting 5 seconds for grip and lift...")
        time.sleep(5)

        # 4. Pinky Support
        print("-> Rotating Pinky (ID 11) 26.5° ACW for bottom support...")
        self.ctrl.rotate_wrap(11, 26.5, "CCW")
        
        print("✅ Grip sequence finished.")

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

                if not line: continue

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
                elif cmd == "grip":
                    self.do_grip_sequence()
                elif cmd == "info":
                    print(f"port={self.cfg.port}, baud={self.cfg.baud}, model={self.cfg.model}")
                    print(f"motor_ids={self.cfg.motor_ids}")
                    print(f"home_pos={self.cfg.home_pos}, speed={self.cfg.speed}, acc={self.cfg.acc}")
                elif cmd == "selected":
                    print(f"Selected: {self.selection}")
                elif cmd == "list":
                    for sid in self.cfg.motor_ids:
                        ok = self.ctrl.ping(sid)
                        pos_str = "NA"
                        try:
                            pos, spd, res, err = self.ctrl.read_pos_speed(sid)
                            if res == COMM_SUCCESS: pos_str = str(pos)
                        except Exception: pass
                        print(f"ID {sid:>3} | ping={'OK' if ok else 'NO'} | pos={pos_str:>4}")
                elif cmd == "select":
                    if not rest: continue
                    sub = rest[0].lower()
                    if sub == "all": self.selection = list(self.cfg.motor_ids)
                    elif sub == "none": self.selection = []
                    else:
                        try:
                            ids = [int(x) for x in rest]
                            self.selection = self._valid_ids(ids)
                        except ValueError: print("❌ IDs must be integers.")
                    print(f"✅ Selected: {self.selection}")
                elif cmd == "add":
                    try:
                        ids = self._valid_ids([int(x) for x in rest])
                        s = set(self.selection) | set(ids)
                        self.selection = sorted(list(s))
                    except ValueError: print("❌ IDs must be integers.")
                elif cmd == "remove":
                    try:
                        ids = {int(x) for x in rest}
                        self.selection = [x for x in self.selection if x not in ids]
                    except ValueError: print("❌ IDs must be integers.")
                elif cmd == "ping":
                    for sid in self.selection:
                        print(f"ID {sid:>3}: {'OK' if self.ctrl.ping(sid) else 'NO'}")
                elif cmd == "pos":
                    self._print_positions(self.selection)
                elif cmd == "torque":
                    if rest:
                        enable = rest[0].lower() == "on"
                        for sid in self.selection: self.ctrl.torque(sid, enable)
                        self._print_positions(self.selection)
                elif cmd == "home":
                    for sid in self.selection: self.ctrl.move_pos(sid, self.cfg.home_pos)
                    time.sleep(self.cfg.poll_delay_ms / 1000.0)
                    self._print_positions(self.selection)
                elif cmd == "move":
                    if rest:
                        try:
                            pos = int(rest[0])
                            for sid in self.selection: self.ctrl.move_pos(sid, pos)
                            time.sleep(self.cfg.poll_delay_ms / 1000.0)
                            self._print_positions(self.selection)
                        except ValueError: print("❌ pos must be integer")
                elif cmd == "rotate":
                    if len(rest) >= 2:
                        direction = rest[0].upper()
                        try:
                            deg = float(rest[1])
                            for sid in self.selection: self.ctrl.rotate_wrap(sid, deg, direction)
                            time.sleep(self.cfg.poll_delay_ms / 1000.0)
                            self._print_positions(self.selection)
                        except ValueError: print("❌ deg must be a number")
                elif cmd == "watch":
                    ms = int(rest[0]) if rest else self.cfg.poll_delay_ms
                    print("Watching... Ctrl+C to stop.")
                    try:
                        while True:
                            self._print_positions(self.selection)
                            time.sleep(ms / 1000.0)
                    except KeyboardInterrupt: print("\nStopped.")
                elif cmd == "reset_turns":
                    for sid in self.selection: self.ctrl.turns[sid] = 0
                    print("✅ Turns reset.")
                else:
                    print("Unknown command. Type 'help'.")
        finally:
            self.ctrl.close()

def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="servo_config.json")
    args = ap.parse_args()
    cfg = AppConfig.load(args.config)
    shell = ServoShell(cfg)
    shell.start()

if __name__ == "__main__":
    main()