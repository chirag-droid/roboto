"""
Hand control module for finger servos.
Based on CommandLine.py.
Finger mapping: 4=thumb, 23=index, 24=middle, 25=ring, 26=pinky
Position 2048 = maximum open hand, 800 = closed hand (fist).
"""
import json
import time
from dataclasses import dataclass
from typing import List, Dict, Optional, Union

from scservo_sdk.port_handler import PortHandler
from scservo_sdk.sms_sts import sms_sts
from scservo_sdk.scscl import scscl
from scservo_sdk.scservo_def import *

# Finger servo IDs: 4=thumb, 23=index, 24=middle, 25=ring, 26=pinky
FINGER_IDS: Dict[str, int] = {"thumb": 4, "index": 23, "middle": 24, "ring": 25, "pinky": 26}
FINGER_ID_LIST: List[int] = [4, 23, 24, 25, 26]

# Hand positions (0-4095 range)
POS_OPEN: int = 2048   # Maximum open hand
POS_CLOSED: int = 800  # Closed hand (fist)


@dataclass
class HandConfig:
    port: str = "/dev/ttyUSB0"
    baud: int = 1000000
    model: str = "sms"
    motor_ids: List[int] = None
    speed: int = 1500
    acc: int = 50
    wrap_range: int = 4096
    poll_delay_ms: int = 150

    def __post_init__(self):
        if self.motor_ids is None:
            self.motor_ids = FINGER_ID_LIST.copy()

    @staticmethod
    def load(path: str) -> "HandConfig":
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)

        cfg = HandConfig()
        cfg.port = d.get("port", cfg.port)
        cfg.baud = int(d.get("baud", cfg.baud))
        cfg.model = str(d.get("model", cfg.model)).lower()
        motor_ids = d.get("motor_ids", FINGER_ID_LIST.copy())
        cfg.motor_ids = [m for m in motor_ids if m in FINGER_ID_LIST] or FINGER_ID_LIST.copy()
        cfg.speed = int(d.get("speed", cfg.speed))
        cfg.acc = int(d.get("acc", cfg.acc))
        cfg.wrap_range = int(d.get("wrap_range", cfg.wrap_range))
        cfg.poll_delay_ms = int(d.get("poll_delay_ms", cfg.poll_delay_ms))

        if cfg.model not in ("sms", "scs"):
            raise ValueError("model must be 'sms' or 'scs'")
        return cfg


def _finger_to_id(finger: Union[str, int]) -> int:
    """Resolve finger name or ID to servo ID."""
    if isinstance(finger, int):
        if finger in FINGER_ID_LIST:
            return finger
        raise ValueError(f"Invalid finger ID {finger}. Must be 4, 23, 24, 25, or 26.")
    name = str(finger).lower().strip()
    if name not in FINGER_IDS:
        raise ValueError(f"Invalid finger '{finger}'. Must be: thumb, index, middle, ring, pinky")
    return FINGER_IDS[name]


class HandController:
    """Controls finger servos (4=thumb, 23=index, 24=middle, 25=ring, 26=pinky)."""

    def __init__(self, cfg: Optional[HandConfig] = None):
        self.cfg = cfg or HandConfig()
        self.portHandler = None
        self.servo = None
        self.connected = False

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

    def torque(self, sid: int, enable: bool) -> bool:
        res, err = self.servo.write1ByteTxRx(sid, 40, 1 if enable else 0)
        return res == COMM_SUCCESS

    def move_pos(self, sid: int, pos: int, speed: Optional[int] = None) -> bool:
        """Move servo to position. speed overrides config if given."""
        if not self.connected:
            return False
        pos = int(pos) % self.cfg.wrap_range
        spd = speed if speed is not None else self.cfg.speed
        self.torque(sid, True)
        if isinstance(self.servo, sms_sts):
            self.servo.WritePosEx(sid, pos, spd, self.cfg.acc)
        else:
            self.servo.WritePos(sid, pos, 0, spd)
        return True

    def read_pos(self, sid: int) -> Optional[int]:
        pos, spd, res, err = self.servo.ReadPosSpeed(sid)
        return pos if res == COMM_SUCCESS else None

    def rotate(self, sid: int, angle_deg: float, direction: str, speed: Optional[int] = None) -> Optional[int]:
        """Rotate servo by angle_deg (CW or CCW). Returns target position or None."""
        pos, spd, res, err = self.servo.ReadPosSpeed(sid)
        if res != COMM_SUCCESS:
            return None
        steps = int((angle_deg / 360.0) * (self.cfg.wrap_range - 1))
        if direction.upper() == "CW":
            target = (pos + steps) % self.cfg.wrap_range
        else:
            target = (pos - steps) % self.cfg.wrap_range
        self.move_pos(sid, target, speed)
        return target

    def finger_move(self, finger: Union[str, int], pos: int, speed: Optional[int] = None) -> bool:
        """Move a single finger to position (800-2048). finger: thumb|index|middle|ring|pinky or ID 4,23-26."""
        sid = _finger_to_id(finger)
        pos = max(800, min(2048, int(pos)))
        return self.move_pos(sid, pos, speed)

    def finger_rotate(self, finger: Union[str, int], degrees: float, direction: str, speed: Optional[int] = None) -> Optional[int]:
        """Rotate a finger by degrees. direction: cw or ccw."""
        sid = _finger_to_id(finger)
        return self.rotate(sid, degrees, direction, speed)

    def open_hand(self, speed: Optional[int] = None) -> bool:
        """Move all fingers to open position (2048)."""
        if not self.connected:
            return False
        for sid in FINGER_ID_LIST:
            if sid in self.cfg.motor_ids:
                self.move_pos(sid, POS_OPEN, speed)
        time.sleep(self.cfg.poll_delay_ms / 1000.0)
        return True

    def close_hand(self, speed: Optional[int] = None) -> bool:
        """Move all fingers to closed position (800)."""
        if not self.connected:
            return False
        for sid in FINGER_ID_LIST:
            if sid in self.cfg.motor_ids:
                self.move_pos(sid, POS_CLOSED, speed)
        time.sleep(self.cfg.poll_delay_ms / 1000.0)
        return True

    def move_to_position(self, pos: int, speed: Optional[int] = None) -> bool:
        """Move all fingers to a specific position (800-2048)."""
        if not self.connected:
            return False
        pos = max(800, min(2048, int(pos)))
        for sid in FINGER_ID_LIST:
            if sid in self.cfg.motor_ids:
                self.move_pos(sid, pos, speed)
        time.sleep(self.cfg.poll_delay_ms / 1000.0)
        return True

    def get_positions(self) -> Dict[str, Optional[int]]:
        """Read current positions. Returns {finger_name: position}."""
        return {
            name: self.read_pos(sid)
            for name, sid in FINGER_IDS.items()
            if sid in self.cfg.motor_ids
        }


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Hand finger control (4=thumb, 23=index, 24=middle, 25=ring, 26=pinky)")
    ap.add_argument("--config", default="servo_config.json", help="Path to config JSON")
    ap.add_argument("--finger", choices=["thumb", "index", "middle", "ring", "pinky"], help="Target finger")
    ap.add_argument("--speed", type=int, default=None, help="Speed override (0-4095)")
    ap.add_argument("action", choices=["open", "close", "pos", "rotate"], nargs="?", help="Action")
    ap.add_argument("--pos", type=int, default=None, help="Position for pos (800-2048)")
    ap.add_argument("--deg", type=float, default=None, help="Degrees for rotate")
    ap.add_argument("--dir", choices=["cw", "ccw"], default="cw", help="Rotation direction (default cw)")
    args = ap.parse_args()

    cfg = HandConfig.load(args.config)
    ctrl = HandController(cfg)
    ctrl.connect()

    try:
        if args.action == "open":
            ctrl.open_hand(args.speed)
            print("Hand opened (pos=2048)")
        elif args.action == "close":
            ctrl.close_hand(args.speed)
            print("Hand closed (pos=800)")
        elif args.action == "pos":
            if args.finger and args.pos is not None:
                ctrl.finger_move(args.finger, args.pos, args.speed)
                print(f"{args.finger} -> {args.pos}")
            elif args.pos is not None:
                ctrl.move_to_position(args.pos, args.speed)
                print(f"All fingers -> {args.pos}")
            else:
                print("Need --pos and optionally --finger")
        elif args.action == "rotate" and args.finger and args.deg is not None:
            ctrl.finger_rotate(args.finger, args.deg, args.dir, args.speed)
            print(f"{args.finger} rotate {args.deg}° {args.dir}")
        else:
            pos_dict = ctrl.get_positions()
            for name, pos in pos_dict.items():
                print(f"{name}: pos={pos or 'NA'}")
    finally:
        ctrl.close()


if __name__ == "__main__":
    main()
