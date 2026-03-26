"""
MCP server for hand finger control.
Finger mapping: 4=thumb, 23=index, 24=middle, 25=ring, 26=pinky
Position 2048 = open, 750 = closed. Supports per-finger move, rotation, and speed.
"""
import os
import re
import time
from mcp.server.fastmcp import FastMCP
from starlette.middleware.cors import CORSMiddleware


class FastMCPWithCORS(FastMCP):
    """FastMCP with CORS allowing all origins for HTTP transport."""

    def streamable_http_app(self):
        app = super().streamable_http_app()
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_methods=["*"],
            allow_headers=["*"],
        )
        return app


mcp = FastMCPWithCORS(
    "ST Servo Hand Control",
    json_response=True,
    stateless_http=True,  # No session ID required - works with Cursor/other clients
)

_controller = None
_config_path = os.environ.get("SERVO_CONFIG", "servo_config.json")

# Valid finger names
FINGERS = ("thumb", "index", "middle", "ring", "pinky")


def _get_controller():
    global _controller
    if _controller is None:
        from PinkyHandControl import HandController, HandConfig

        try:
            cfg = HandConfig.load(_config_path)
            _controller = HandController(cfg)
            _controller.connect()
        except Exception as e:
            raise RuntimeError(f"Failed to connect to hand: {e}") from e
    return _controller


def _parse_command(cmd: str) -> dict:
    """
    Parse command string. Examples:
      index move 2048
      middle move 750 speed 1500
      ring rotate 45 cw speed 1000
      pinky rotate 30 ccw
      all open
      all close
    """
    cmd = cmd.lower().strip()
    result = {"finger": None, "action": None, "position": None, "degrees": None, "direction": "cw", "speed": None}

    # Match: all open|close|move N [speed N]
    if cmd.startswith("all "):
        rest = cmd[4:].strip()
        m_speed = re.search(r"speed\s+(\d+)", rest)
        speed_val = int(m_speed.group(1)) if m_speed else None
        if rest.startswith("open"):
            return {"finger": "all", "action": "open", "speed": speed_val}
        if rest.startswith("close"):
            return {"finger": "all", "action": "close", "speed": speed_val}
        m = re.match(r"move\s+(\d+)", rest)
        if m:
            result["finger"] = "all"
            result["action"] = "move"
            result["position"] = int(m.group(1))
            result["speed"] = speed_val
            return result

    parts = cmd.split()
    if len(parts) < 2:
        return result

    finger = parts[0]
    if finger not in FINGERS and finger != "all":
        raise ValueError(f"Unknown finger '{finger}'. Use: thumb, index, middle, ring, pinky, or all")

    if parts[1] == "open":
        result["finger"] = finger
        result["action"] = "open"
        result["speed"] = int(parts[parts.index("speed") + 1]) if "speed" in parts else None
        return result
    if parts[1] == "close":
        result["finger"] = finger
        result["action"] = "close"
        result["speed"] = int(parts[parts.index("speed") + 1]) if "speed" in parts else None
        return result
    if parts[1] == "move" and len(parts) >= 3:
        result["finger"] = finger
        result["action"] = "move"
        result["position"] = int(parts[2])
        if "speed" in parts:
            idx = parts.index("speed")
            if idx + 1 < len(parts):
                result["speed"] = int(parts[idx + 1])
        return result
    if parts[1] == "rotate" and len(parts) >= 4:
        result["finger"] = finger
        result["action"] = "rotate"
        result["degrees"] = float(parts[2])
        result["direction"] = parts[3]  # cw or ccw
        if "speed" in parts:
            idx = parts.index("speed")
            if idx + 1 < len(parts):
                result["speed"] = int(parts[idx + 1])
        return result

    raise ValueError(f"Could not parse command: {cmd}")


@mcp.tool()
def hand_command(command: str) -> str:
    """
    Execute a hand control command. Finger map: 4=thumb, 23=index, 24=middle, 25=ring, 26=pinky.
    Position 2048=open, 750=closed. Speed 0-4095 (default from config).

    Examples:
      thumb move 2048
      index move 2048
      middle move 750 speed 1500
      ring rotate 45 cw speed 1000
      pinky rotate 30 ccw
      all open
      all close
      all move 1500 speed 1200
    """
    ctrl = _get_controller()
    parsed = _parse_command(command)

    if parsed["action"] == "open":
        if parsed["finger"] == "all":
            ctrl.open_hand(parsed["speed"])
            return "Hand opened (pos=2048)"
        ctrl.finger_move(parsed["finger"], 2048, parsed["speed"])
        return f"{parsed['finger']} opened (pos=2048)"

    if parsed["action"] == "close":
        if parsed["finger"] == "all":
            ctrl.close_hand(parsed["speed"])
            return "Hand closed (pos=750)"
        ctrl.finger_move(parsed["finger"], 750, parsed["speed"])
        return f"{parsed['finger']} closed (pos=750)"

    if parsed["action"] == "move":
        if parsed["finger"] == "all":
            ctrl.move_to_position(parsed["position"], parsed["speed"])
            return f"All fingers -> {parsed['position']}"
        ctrl.finger_move(parsed["finger"], parsed["position"], parsed["speed"])
        return f"{parsed['finger']} -> {parsed['position']}"

    if parsed["action"] == "rotate":
        ctrl.finger_rotate(parsed["finger"], parsed["degrees"], parsed["direction"], parsed["speed"])
        return f"{parsed['finger']} rotate {parsed['degrees']}° {parsed['direction']}"

    return "Unknown action"


@mcp.tool()
def finger_move(finger: str, position: int, speed: int = 1500) -> str:
    """
    Move a single finger to position (750=closed, 2048=open).
    finger: thumb | index | middle | ring | pinky
    position: 750-2048
    speed: 0-4095 (default 1500)
    """
    ctrl = _get_controller()
    ctrl.finger_move(finger, position, speed)
    return f"{finger} moved to {position} (speed={speed})"


@mcp.tool()
def finger_rotate(finger: str, degrees: float, direction: str = "cw", speed: int = 1500) -> str:
    """
    Rotate a finger by degrees. direction: cw or ccw.
    finger: thumb | index | middle | ring | pinky
    speed: 0-4095 (default 1500)
    """
    ctrl = _get_controller()
    ctrl.finger_rotate(finger, degrees, direction, speed)
    return f"{finger} rotated {degrees}° {direction} (speed={speed})"


@mcp.tool()
def hand_open(speed: int = 1500) -> str:
    """Open all fingers to position 2048."""
    ctrl = _get_controller()
    ctrl.open_hand(speed)
    return "Hand opened (pos=2048)"


@mcp.tool()
def hand_close(speed: int = 1500) -> str:
    """Close all fingers to position 750."""
    ctrl = _get_controller()
    ctrl.close_hand(speed)
    return "Hand closed (pos=750)"


@mcp.tool()
def hand_dance(bpm: int = 120, duration_beats: int = 16) -> str:
    """
    Make the hand dance with rhythm and beats. Choreography: pulse (close/open),
    finger wave (thumb→pinky), reverse wave, then pulse again.
    bpm: beats per minute (default 120). duration_beats: total beats (default 16).
    """
    ctrl = _get_controller()
    beat_ms = 60_000 / max(60, min(180, bpm))  # 60–180 BPM
    beat = beat_ms / 1000.0
    speed = 1800

    def wait(n=1):
        time.sleep(beat * n)

    beat_count = 0
    try:
        # Bar 1–2: Pulse (close, open, close, open)
        ctrl.close_hand(speed)
        wait()
        ctrl.open_hand(speed)
        wait()
        ctrl.close_hand(speed)
        wait()
        ctrl.open_hand(speed)
        wait()

        beat_count += 8
        if beat_count >= duration_beats:
            return f"Dance done ({beat_count} beats)"

        # Bar 3: Wave – close fingers thumb → pinky (one per half-beat)
        for f in FINGERS:
            ctrl.finger_move(f, 800, speed)
            wait(0.5)
        wait(0.5)

        beat_count += 4
        if beat_count >= duration_beats:
            return f"Dance done ({beat_count} beats)"

        # Bar 4: Open all, then reverse wave – close pinky → thumb
        ctrl.open_hand(speed)
        wait()
        for f in reversed(FINGERS):
            ctrl.finger_move(f, 800, speed)
            wait(0.5)
        wait(0.5)

        beat_count += 4
        if beat_count >= duration_beats:
            return f"Dance done ({beat_count} beats)"

        # Final: Open and hold
        ctrl.open_hand(speed)
        return f"Dance complete ({beat_count + 2} beats @ {bpm} BPM)"
    except Exception as e:
        return f"Dance stopped: {e}"


@mcp.tool()
def hand_get_positions() -> str:
    """Read current positions of all fingers: thumb, index, middle, ring, pinky."""
    ctrl = _get_controller()
    pos_dict = ctrl.get_positions()
    return str(pos_dict)


@mcp.resource("hand://info")
def hand_info() -> str:
    """Hand control: 4=thumb, 23=index, 24=middle, 25=ring, 26=pinky. Pos 2048=open, 750=closed."""
    return (
        "ST Servo Hand Control\n"
        "Fingers: thumb(4), index(23), middle(24), ring(25), pinky(26)\n"
        "Position 2048 = open, 750 = closed\n"
        "Tools: hand_command, finger_move, finger_rotate, hand_open, hand_close, hand_get_positions"
    )


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
