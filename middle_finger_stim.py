#!/usr/bin/env python3
"""
Middle finger stimulation - runs for specified duration (default 2 min).
Palm down, middle finger taps repeatedly.
Usage: python middle_finger_stim.py [--duration 120] [--speed 3000]
"""
import argparse
import time
import os
import sys

# Ensure we can import from this package
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PinkyHandControl import HandController, HandConfig

POS_OPEN = 2048
POS_CLOSED = 750  # MCP uses 750; PinkyHandControl uses 800 for "closed" - use 750 for tap


def main():
    ap = argparse.ArgumentParser(description="Middle finger stimulation (palm down, tapping)")
    ap.add_argument("--duration", type=int, default=120, help="Duration in seconds (default 120 = 2 min)")
    ap.add_argument("--speed", type=int, default=3000, help="Move speed 0-4095 (default 3000)")
    ap.add_argument("--config", default=None, help="Path to servo_config.json (default: SERVO_CONFIG or servo_config.json)")
    args = ap.parse_args()

    config_path = args.config or os.environ.get("SERVO_CONFIG", "servo_config.json")
    cfg = HandConfig.load(config_path)
    ctrl = HandController(cfg)

    print(f"Connecting... Running middle finger stimulation for {args.duration}s at speed {args.speed}")
    ctrl.connect()

    try:
        # Start flat (all open)
        ctrl.finger_move("thumb", POS_OPEN, args.speed)
        ctrl.finger_move("index", POS_OPEN, args.speed)
        ctrl.finger_move("middle", POS_OPEN, args.speed)
        ctrl.finger_move("ring", POS_OPEN, args.speed)
        ctrl.finger_move("pinky", POS_OPEN, args.speed)
        time.sleep(0.5)

        start = time.time()
        tap_count = 0
        interval = 0.4  # sec between half-moves (down or up)

        while (time.time() - start) < args.duration:
            ctrl.finger_move("middle", POS_CLOSED, args.speed)
            time.sleep(interval)
            ctrl.finger_move("middle", POS_OPEN, args.speed)
            time.sleep(interval)
            tap_count += 1
            elapsed = time.time() - start
            if tap_count % 15 == 0:
                print(f"  {elapsed:.0f}s elapsed, {tap_count} taps...")

        print(f"Done. {tap_count} taps in {args.duration}s")
    finally:
        ctrl.close()


if __name__ == "__main__":
    main()
