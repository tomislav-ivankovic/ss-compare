#!/usr/bin/env python3
"""Records sidesteps, sidewalks and their b/db cancels by driving Irony's MCP server.

Needs the game running with Irony injected and Irony's MCP server enabled (T7 port 33137, T8 port 33138).
Writes one raw file per (character, move) into the output directory. See README.md for the format.
"""

import argparse
import json
import os
import re
import signal
import sys
import time
import urllib.error
import urllib.request

PROTOCOL_VERSION = "2026-07-28"
DEFAULT_PORTS = {"t7": 33137, "t8": 33138}
DEFAULT_STAGES = {"t7": "INFINITE AZURE", "t8": "COLISEUM OF FATE"}
DEFAULT_OPPONENT = "JIN"
SLOTS = [f"slot_{i}" for i in range(1, 11)]  # one save state per sample
MOVES = ("ssl", "ssr", "swl", "swr")
CANCELS = ("b", "db")
CLEAR_TAI_EVERY = 500
SNAPSHOT_ROUND_FRAME = 60
FORMAT_VERSION = 2

FRAME_SELECTION = [
    "/game",
    "/game_version",
    "/floor_z",
    "/players/0/character_id",
    "/players/0/animation_id",
    "/players/0/animation_frame",
    "/players/0/animation_total_frames",
    "/players/0/input",
    "/players/0/root_position",
    "/players/0/body_rotation",
    "/players/0/hurt_cylinders/*/cylinder",
    "/players/0/player_colliders",
    "/players/0/can_move",
    "/players/0/can_interact",
    "/players/0/move_phase",
    "/players/0/posture",
    "/players/1/root_position",
]


class ToolError(Exception):
    pass


class Irony:
    def __init__(self, port, attempts=3):
        self.url = f"http://127.0.0.1:{port}/mcp"
        self.attempts = attempts

    def call(self, name, arguments=None):
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": name,
                "arguments": arguments or {},
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        }
        request = urllib.request.Request(
            self.url,
            data=json.dumps(body).encode(),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Mcp-Method": "tools/call",
                "Mcp-Name": name,
                "MCP-Protocol-Version": PROTOCOL_VERSION,
            },
        )
        for attempt in range(1, self.attempts + 1):
            try:
                with urllib.request.urlopen(request, timeout=300) as response:
                    reply = json.load(response)
                break
            except (urllib.error.URLError, ConnectionError, TimeoutError) as error:
                if attempt == self.attempts:
                    raise
                print(f"  connection problem calling {name} ({error}), retrying...", file=sys.stderr)
                time.sleep(2 * attempt)
        if "error" in reply:
            raise ToolError(f"{name}: {reply['error'].get('message')}")
        result = reply["result"]
        if result.get("isError"):
            text = " ".join(c.get("text", "") for c in result.get("content", []))
            raise ToolError(f"{name}: {text}")
        return result.get("structuredContent")

    def print_logs(self):
        try:
            logs = self.call("get_logs", {"level": "warn", "limit": 10})
            print(f"  Irony log: {json.dumps(logs)}", file=sys.stderr)
        except Exception as error:
            print(f"  failed to read Irony's log: {error}", file=sys.stderr)


def move_inputs(move, ss_length, sw_length):
    direction = "u" if move.endswith("l") else "d"
    if move.startswith("ss"):
        return [direction] + [""] * (ss_length - 1)
    return [direction, ""] + [direction] * (sw_length - 2)


def parse_frames(text, length):
    """Parses '1-' (default), '1-10' or '1,5,9' into the cancel frames inside the move."""
    frames = set()
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            start, end = part.split("-", 1)
            start = int(start) if start else 1
            end = int(end) if end else length - 1
            frames.update(range(start, end + 1))
        elif part:
            frames.add(int(part))
    return sorted(k for k in frames if 1 <= k < length)


def find_entity(entities, text, kind):
    for entity in entities:
        if text.isdigit() and entity["id"] == int(text):
            return entity
        if entity["name"].strip().lower() == text.strip().lower():
            return entity
    known = ", ".join(e["name"].strip() for e in entities)
    raise SystemExit(f"Unknown {kind} '{text}'. Known: {known}")


def file_name_part(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def raw_path(out, game, version, character, move):
    return os.path.join(out, f"{game}-{version}-{file_name_part(character['name'])}-{move}.json")


def sample_starts(idle_total, args):
    """Idle frames (counted 1 to idle_total, like the game) the samples start on: spread evenly over the first
    idle_window frames of the idle animation, or over the whole animation when it is shorter. Long idles have parts
    (like dances) that only play when the player stands still for seconds, so they are left out."""
    span = min(idle_total, args.idle_window)
    return [1 + round(i * span / args.samples) for i in range(args.samples)]


def is_recorded(path, args):
    """A file counts as recorded when it has the current format and was recorded with the same settings."""
    try:
        with open(path) as file:
            raw = json.load(file)
    except (OSError, ValueError):
        return False
    samples = raw.get("samples", [])
    idle_total = raw.get("idle", {}).get("total_frames", 0)
    if (
        raw.get("format_version") != FORMAT_VERSION
        or raw.get("cancel_window") != args.cancel_window
        or len(samples) != args.samples
    ):
        return False
    if all("idle_frame" in sample for sample in samples):
        return [sample["idle_frame"] for sample in samples] == sample_starts(idle_total, args)
    # Recorded before the samples had their own snapshots: they waited in the idle animation instead, spread evenly
    # over all of it. That is the same kind of sample when the whole idle animation fits in the idle window.
    old_waits = [round(i * idle_total / args.samples) for i in range(args.samples)]
    return idle_total <= args.idle_window and [sample.get("wait") for sample in samples] == old_waits


def write_json(path, value):
    temporary = path + ".tmp"
    with open(temporary, "w") as file:
        json.dump(value, file, separators=(",", ":"))
    os.replace(temporary, path)


class Recorder:
    def __init__(self, irony):
        self.irony = irony
        self.runs = 0
        self.run_seconds = 0.0

    def play(self, rows, slot):
        """Plays the player 1 inputs from the sample's snapshot, recording one frame per row."""
        if self.runs and self.runs % CLEAR_TAI_EVERY == 0:
            self.irony.call("clear_tai_sequence")
        started = time.monotonic()
        self.irony.call("edit_tai_sequence", {"rows": [{"player_1": row} for row in rows]})
        self.irony.call(
            "play_tai",
            {
                "enable_player_1": True,
                "enable_player_2": False,
                "range": "sequence",
                "repeat": False,
                "fast_simulation": True,
                "restore_slot": slot,
                "recording_mode": "clear_and_record",
                "wait": True,
            },
        )
        self.runs += 1
        self.run_seconds += time.monotonic() - started

    def frames(self, start, limit):
        selection = ["/frames/*" + pointer for pointer in FRAME_SELECTION]
        frames = self.irony.call("get_frames", {"start": start, "limit": limit, "selection": selection})["frames"]
        if len(frames) != limit:
            raise ToolError(f"Expected {limit} recorded frames from {start}, got {len(frames)}.")
        return frames

    def frame(self, index):
        return self.irony.call("get_frame", {"frame_index": index, "selection": FRAME_SELECTION})

    def record_move(self, inputs, starts, cancels, cancel_frames, cancel_window):
        samples = []
        for slot, start in zip(SLOTS, starts):
            self.play(inputs, slot)
            frames = self.frames(0, len(inputs))
            first = frames[0]["players"][0]["animation_frame"]
            if first != start:
                raise ToolError(f"The sample from {slot} started on idle frame {first} instead of {start}.")
            samples.append({"idle_frame": start, "frames": frames})
        recorded_cancels = {}
        for cancel in cancels:
            entries = []
            for k in cancel_frames:
                poses = []
                for slot in SLOTS[: len(starts)]:
                    # The cancel input is pressed on move frame k and held, the game shows it from frame k + 1.
                    self.play(inputs[:k] + [cancel] * (cancel_window + 1), slot)
                    poses.append(self.frames(k + 1, cancel_window))
                entries.append({"frame": k, "samples": poses})
            recorded_cancels[cancel] = entries
        return samples, recorded_cancels


def wait_for_round_frame(irony, frame, timeout=30):
    """The game ignores input for the first frames of a round, so snapshots are taken after that."""
    irony.call("go_live")
    deadline = time.monotonic() + timeout
    while True:
        try:
            current = irony.call("get_frame", {"selection": ["/frames_since_round_start"]})["frames_since_round_start"]
        except ToolError:
            current = None
        if current is not None and current >= frame:
            return
        if time.monotonic() > deadline:
            raise ToolError(f"The round did not reach frame {frame} in {timeout} s (at {current}).")
        time.sleep(0.1)


def idle_state(irony):
    frame = irony.call(
        "get_frame",
        {"selection": ["/players/0/animation_id", "/players/0/animation_frame", "/players/0/animation_total_frames"]},
    )
    player = frame["players"][0]
    return player["animation_id"], player["animation_frame"], player["animation_total_frames"]


MAX_IDLE_SEARCH = 2000  # frames to step at most while looking for the start of the idle animation
CROUCH_FRAMES = 20  # how long d is held to crouch, when standing back up is needed to restart the idle animation


def step_to_idle_start(irony, idle_id, skip_other_animations):
    """Steps until the idle animation starts on frame 1, taking the first sample's snapshot before every step, so the
    snapshot is from the frame before. Returns False when another animation loops instead, the idle never comes back.

    With skip_other_animations, an animation other than the idle is fast-forwarded to its last frame. That is only
    right when nothing interrupts it, so not while standing back up."""
    started = set()
    for _ in range(MAX_IDLE_SEARCH):
        irony.call("take_snapshot", {"slot": SLOTS[0]})
        irony.call("advance_simulation", {"frames": 1})
        current_id, frame, current_total = idle_state(irony)
        if current_id == idle_id and frame == 1:
            return True
        if current_id != idle_id and frame == 1:
            if current_id in started:
                return False
            started.add(current_id)
        if skip_other_animations and current_id != idle_id and current_total - frame > 1:
            irony.call("advance_simulation", {"frames": current_total - frame - 1})
    raise ToolError(f"Idle animation {idle_id} did not start again within {MAX_IDLE_SEARCH} frames.")


def take_sample_snapshots(irony, args):
    """Pauses the game and steps it through player 1's idle animation, taking one snapshot per sample right before
    the sample's start. So every run starts its inputs right away instead of waiting in the idle animation.
    Returns the idle animation (id, total frames) and the idle frames the samples start on.

    The first sample starts on idle frame 1, so the idle animation has to start again first:
    - Usually it just loops, or plays a variation first (Azucena in Tekken 8 has some of about 150 frames).
    - Some characters switch to a variation that loops forever (Raven in Tekken 8). Then player 1 holds d to crouch
      and stands back up, which ends in the idle animation's frame 1 like the end of any move, in the same spot."""
    irony.call("set_simulation_mode", {"mode": "paused"})
    idle_id, frame, idle_total = idle_state(irony)
    starts = sample_starts(idle_total, args)
    if frame < idle_total:
        irony.call("advance_simulation", {"frames": idle_total - frame})
    if not step_to_idle_start(irony, idle_id, skip_other_animations=True):
        print(f"  idle animation {idle_id} does not come back, crouching and standing up to restart it.")
        irony.call("take_snapshot", {"slot": SLOTS[0]})
        irony.call("clear_tai_sequence")
        irony.call("edit_tai_sequence", {"rows": [{"player_1": "d"}] * CROUCH_FRAMES})
        irony.call(
            "play_tai",
            {
                "enable_player_1": True,
                "enable_player_2": False,
                "range": "sequence",
                "repeat": False,
                "fast_simulation": True,
                "restore_slot": SLOTS[0],
                "recording_mode": "clear_and_record",
                "wait": True,
            },
        )
        irony.call("go_live")  # Playing with recording shows the recording, but stepping needs the live game.
        if not step_to_idle_start(irony, idle_id, skip_other_animations=False):
            raise ToolError(f"Idle animation {idle_id} did not start again after standing up.")
    frame = 1
    # Now on idle frame 1. The other samples start later in this same cycle of the idle animation.
    for slot, start in zip(SLOTS[1:], starts[1:]):
        target = start - 1  # A run's first recorded frame is one frame after its snapshot.
        irony.call("advance_simulation", {"frames": target - frame})
        current_id, frame, _ = idle_state(irony)
        if current_id != idle_id or frame != target:
            raise ToolError(f"Expected idle animation {idle_id} at frame {target}, got {current_id} at frame {frame}.")
        irony.call("take_snapshot", {"slot": slot})
    return idle_id, idle_total, starts


def resume_simulation(irony):
    """Back to real time, so menus and loading work. Fails harmlessly where the simulation cannot be controlled."""
    try:
        irony.call("set_simulation_mode", {"mode": "realtime"})
    except ToolError:
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--game", required=True, choices=sorted(DEFAULT_PORTS))
    parser.add_argument("--port", type=int, help="Irony MCP port (default: 33137 for t7, 33138 for t8)")
    parser.add_argument("--characters", help="comma separated names or IDs (default: every regular character)")
    parser.add_argument("--moves", default=",".join(MOVES), help="comma separated moves (default: %(default)s)")
    parser.add_argument("--samples", type=int, default=5, help="samples spread over the idle animation (default: 5)")
    parser.add_argument(
        "--idle-window", type=int, default=120,
        help="spread the samples over at most this many first frames of the idle animation (default: %(default)s)",
    )
    parser.add_argument("--cancels", default=",".join(CANCELS), help="b, db, both or none (default: %(default)s)")
    parser.add_argument("--cancel-frames", default="1-", help="move frames to cancel on: 1-, 1-10 or 1,5,9")
    parser.add_argument("--cancel-window", type=int, default=10, help="frames recorded after each cancel (default: %(default)s)")
    parser.add_argument("--ss-length", type=int, default=43, help="sidestep frames (default: %(default)s)")
    parser.add_argument("--sw-length", type=int, default=70, help="sidewalk frames (default: %(default)s)")
    parser.add_argument("--stage", help="stage name or ID (default: COLISEUM OF FATE in t8, INFINITE AZURE in t7)")
    parser.add_argument("--opponent", default=DEFAULT_OPPONENT, help="opponent name or ID (default: %(default)s)")
    parser.add_argument("--out", default="recordings", help="output directory (default: %(default)s)")
    parser.add_argument("--force", action="store_true", help="re-record files that already exist")
    parser.add_argument("--dry-run", action="store_true", help="only print what would be recorded")
    args = parser.parse_args()

    moves = [m.strip().lower() for m in args.moves.split(",") if m.strip()]
    for move in moves:
        if move not in MOVES:
            raise SystemExit(f"Unknown move '{move}'. Known: {', '.join(MOVES)}")
    cancels = [] if args.cancels == "none" else [c.strip() for c in args.cancels.split(",") if c.strip()]
    for cancel in cancels:
        if cancel not in CANCELS:
            raise SystemExit(f"Unknown cancel '{cancel}'. Known: {', '.join(CANCELS)}, none")
    if not 1 <= args.samples <= len(SLOTS):
        raise SystemExit(f"--samples must be from 1 to {len(SLOTS)} (one save state slot each).")
    if args.idle_window < 1:
        raise SystemExit("--idle-window must be at least 1.")
    if args.cancel_window < 1:
        raise SystemExit("--cancel-window must be at least 1.")

    irony = Irony(args.port or DEFAULT_PORTS[args.game])
    # The game is paused while recording. Stopping the script (Ctrl+C or a kill) puts it back to real time.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        record_all(irony, args, moves, cancels)
    finally:
        resume_simulation(irony)


def record_all(irony, args, moves, cancels):
    character_list = irony.call("list_characters")["characters"]
    stage_list = irony.call("list_stages")["stages"]
    regular = [c for c in character_list if c["kind"] == "regular"]
    if args.characters:
        characters = [find_entity(character_list, text, "character") for text in args.characters.split(",")]
    else:
        characters = regular
    opponent = find_entity(character_list, args.opponent, "character")
    stage = find_entity(stage_list, args.stage or DEFAULT_STAGES[args.game], "stage")

    plan = {move: move_inputs(move, args.ss_length, args.sw_length) for move in moves}
    cancel_frames = {move: parse_frames(args.cancel_frames, len(inputs)) for move, inputs in plan.items()}
    runs_per_character = sum(args.samples * (1 + len(cancels) * len(cancel_frames[m])) for m in moves)
    print(
        f"{len(characters)} characters x {len(moves)} moves, {args.samples} samples, cancels {cancels or 'none'}: "
        f"{runs_per_character} runs per character, {runs_per_character * len(characters)} in total "
        f"(vs {opponent['name']} on {stage['name'].strip()})."
    )
    if args.dry_run:
        return

    os.makedirs(args.out, exist_ok=True)
    recorder = Recorder(irony)
    started = time.monotonic()
    # The game version is only readable in a match, so it is known after the first practice setup.
    version = None
    for index, character in enumerate(characters, 1):
        label = f"[{index}/{len(characters)}] {character['name']}"

        def missing_moves():
            return [m for m in moves if args.force or not is_recorded(raw_path(args.out, args.game, version, character, m), args)]

        if version is not None and not missing_moves():
            print(f"{label}: already recorded, skipping.")
            continue
        print(f"{label}: setting up practice...", flush=True)
        resume_simulation(irony)
        irony.call(
            "setup_practice",
            {
                "side": "player_1",
                "character_id": character["id"],
                "opponent_character_id": opponent["id"],
                "stage_id": stage["id"],
            },
        )
        wait_for_round_frame(irony, SNAPSHOT_ROUND_FRAME)
        version = irony.call("get_frame", {"selection": ["/game_version"]})["game_version"]
        todo = missing_moves()
        if not todo:
            print(f"{label}: already recorded, skipping.")
            continue
        try:
            idle_id, idle_total, starts = take_sample_snapshots(irony, args)
        except ToolError as error:
            print(f"{label}: {error}", file=sys.stderr)
            irony.print_logs()
            print(f"{label}: skipped, run again to retry.", file=sys.stderr)
            continue
        print(f"{label}: idle animation {idle_id} of {idle_total} frames, samples start on idle frames {starts}.", flush=True)
        for move in todo:
            move_started = time.monotonic()
            try:
                samples, recorded_cancels = recorder.record_move(
                    plan[move], starts, cancels, cancel_frames[move], args.cancel_window
                )
            except ToolError as error:
                print(f"{label} {move}: {error}", file=sys.stderr)
                irony.print_logs()
                print(f"{label} {move}: skipped, run again to retry.", file=sys.stderr)
                continue
            write_json(
                raw_path(args.out, args.game, version, character, move),
                {
                    "format_version": FORMAT_VERSION,
                    "game": args.game,
                    "game_version": version,
                    "character": {"id": character["id"], "name": character["name"]},
                    "opponent": {"id": opponent["id"], "name": opponent["name"]},
                    "stage": {"id": stage["id"], "name": stage["name"].strip()},
                    "move": move,
                    "inputs": plan[move],
                    "cancel_window": args.cancel_window,
                    "idle_window": args.idle_window,
                    "idle": {"animation_id": idle_id, "total_frames": idle_total},
                    "samples": samples,
                    "cancels": recorded_cancels,
                },
            )
            elapsed = time.monotonic() - started
            average = recorder.run_seconds / max(recorder.runs, 1)
            print(
                f"{label} {move}: done in {time.monotonic() - move_started:.0f} s "
                f"({average * 1000:.0f} ms per run, {elapsed / 60:.1f} min total).",
                flush=True,
            )


if __name__ == "__main__":
    main()
