#!/usr/bin/env python3
"""Turns the raw recordings made by record.py into the website's data files.

Reads every recording in the input directory, moves each sample into the comparison coordinate system, reduces the
samples to a mean and a standard deviation per skeleton point, delta-encodes the frames and writes
public/data/<game>-<version>-<character>-<move>.json plus public/catalog.json. See README.md for the format.
"""

import argparse
import glob
import json
import math
import os
import re
import sys

FORMAT_VERSION = 4
RAW_FORMAT_VERSION = 2
# Numbers are stored as integers: positions and sizes in 0.1 units, rotations in 0.001 radians.
POSITION_SCALE = 10
ROTATION_SCALE = 1000
STATE_KEYS = ("anim", "frame", "input", "phase", "posture", "can_move", "can_interact")
# Joints with both a hurt cylinder and a player collider. The collider's center is the joint. The hurt cylinder is
# usually centered on it too, but can be stretched up or down (Fahkumram's knees in Tekken 7), so the skeleton uses
# the collider and the cylinder is stored as an offset from it.
JOINTS_WITH_COLLIDERS = ("left_elbow", "right_elbow", "left_knee", "right_knee", "left_ankle", "right_ankle")
# The site derives these instead of storing them. build.py checks that they hold for every frame.
NECK_FROM_HEAD = (0.0, 0.0, -12.0)
LOWER_TORSO_FROM_UPPER_TORSO = (0.0, 0.0, -6.0)
TOLERANCE = 0.01


class BuildError(Exception):
    pass


def skeleton(player):
    """The skeleton point of every hurt cylinder and how far the cylinder's center is above it (negative: below).

    Also checks that the points that are not stored can be derived: the colliders without a hurt cylinder (neck, lower
    torso) are fixed offsets of hurt cylinder centers, and the root is the lower torso collider's center."""
    cylinders = {name: value["cylinder"]["center"] for name, value in player["hurt_cylinders"].items()}
    colliders = {name: value["center"] for name, value in player["player_colliders"].items()}
    points = {}
    offsets = {}
    for name, center in cylinders.items():
        point = colliders[name] if name in JOINTS_WITH_COLLIDERS else center
        if math.dist(center[:2], point[:2]) > TOLERANCE:
            raise BuildError(f"Hurt cylinder {name} is no longer straight above or below its joint.")
        points[name] = point
        offsets[name] = center[2] - point[2]
    expected = {
        "neck": [c + o for c, o in zip(cylinders["head"], NECK_FROM_HEAD)],
        "lower_torso": [c + o for c, o in zip(cylinders["upper_torso"], LOWER_TORSO_FROM_UPPER_TORSO)],
    }
    for name, point in expected.items():
        if math.dist(point, colliders[name]) > TOLERANCE:
            raise BuildError(f"Collider {name} is no longer derivable from the hurt cylinders.")
    if math.dist(player["root_position"], colliders["lower_torso"]) > TOLERANCE:
        raise BuildError("The root is no longer the lower torso collider's center.")
    return points, offsets


def axes_of(first_frame):
    """P2's root is the origin and P1's root lies on -X, both measured in the floor plane."""
    p1 = first_frame["players"][0]["root_position"]
    p2 = first_frame["players"][1]["root_position"]
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    length = math.hypot(dx, dy)
    if length < 1e-6:
        raise BuildError("Players are on top of each other in the first frame.")
    x_axis = (dx / length, dy / length)
    return {"origin": (p2[0], p2[1], first_frame["floor_z"]), "x_axis": x_axis, "angle": math.atan2(x_axis[1], x_axis[0])}


def transform_point(point, axes):
    ox, oy, oz = axes["origin"]
    cx, cy = axes["x_axis"]
    x, y, z = point[0] - ox, point[1] - oy, point[2] - oz
    # A rotation (not a reflection), so angles and the "0 = +X, pi/2 = +Y" convention survive.
    return (x * cx + y * cy, -x * cy + y * cx, z)


def sample_frame(frame, axes):
    """One sample's frame in the comparison coordinate system, not rounded yet."""
    player = frame["players"][0]
    points, offsets = skeleton(player)
    return {
        "anim": player["animation_id"],
        "frame": player["animation_frame"],
        "input": player["input"],
        "phase": player.get("move_phase"),
        "posture": player.get("posture"),
        "can_move": player.get("can_move"),
        "can_interact": player.get("can_interact"),
        "rot": player["body_rotation"] - axes["angle"],
        "points": {name: transform_point(point, axes) for name, point in points.items()},
        "offsets": offsets,  # vertical, so the transform (a rotation about Z) does not change them
        "sizes": {name: (v["cylinder"]["radius"], v["cylinder"]["half_height"]) for name, v in player["hurt_cylinders"].items()},
    }


def scaled(value, scale):
    return int(round(value * scale))


def reduce_samples(frames, names):
    """Mean and standard deviation over the samples of one frame. Values the samples disagree on become '?'.

    p = [x, y, z, sigma] per point in the order of names, s = [radius, half_height] per point and o = the hurt
    cylinder's center height above the point, all flattened.
    """
    count = len(frames)
    result = {}
    for key in STATE_KEYS:
        values = [f[key] for f in frames]
        result[key] = values[0] if all(v == values[0] for v in values) else "?"
    sin = sum(math.sin(f["rot"]) for f in frames)
    cos = sum(math.cos(f["rot"]) for f in frames)
    result["rot"] = scaled(math.atan2(sin, cos), ROTATION_SCALE)
    points = []
    sizes = []
    offsets = []
    for name in names:
        vectors = [f["points"][name] for f in frames]
        mean = [sum(v[i] for v in vectors) / count for i in range(3)]
        sigma = math.sqrt(sum(math.dist(v, mean) ** 2 for v in vectors) / count)
        points += [scaled(x, POSITION_SCALE) for x in mean] + [scaled(sigma, POSITION_SCALE)]
        sizes += [scaled(sum(f["sizes"][name][i] for f in frames) / count, POSITION_SCALE) for i in range(2)]
        offsets.append(scaled(sum(f["offsets"][name] for f in frames) / count, POSITION_SCALE))
    result["p"] = points
    result["s"] = sizes
    result["o"] = offsets
    return result


def delta(previous, current):
    """Only the values of current that differ from previous. p becomes the change of each number since previous,
    because points move little from frame to frame."""
    result = {}
    for key, value in current.items():
        if value == previous.get(key):
            continue
        result[key] = [a - b for a, b in zip(value, previous[key])] if key == "p" else value
    return result


def apply_delta(previous, change):
    result = dict(previous)
    for key, value in change.items():
        result[key] = [a + b for a, b in zip(previous[key], value)] if key == "p" else value
    return result


def encode(frames, start=None):
    """Delta-encodes frames. Without start the first frame is stored whole, with start it is a delta to start."""
    encoded = []
    previous = start
    for frame in frames:
        encoded.append(frame if previous is None else delta(previous, frame))
        previous = frame
    decoded = []
    previous = start
    for change in encoded:
        previous = change if previous is None else apply_delta(previous, change)
        decoded.append(previous)
    if decoded != frames:
        raise BuildError("Delta encoding did not round-trip.")
    return encoded


def file_name_part(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def convert_recording(raw):
    axes = [axes_of(sample["frames"][0]) for sample in raw["samples"]]
    samples = [[sample_frame(frame, a) for frame in sample["frames"]] for sample, a in zip(raw["samples"], axes)]
    length = len(raw["inputs"])
    if any(len(s) != length for s in samples):
        raise BuildError("Samples have different lengths.")
    names = sorted(samples[0][0]["points"])
    frames = [reduce_samples([s[i] for s in samples], names) for i in range(length)]
    cancels = {}
    for cancel, entries in raw["cancels"].items():
        converted = []
        for entry in entries:
            k = entry["frame"]
            windows = [[sample_frame(frame, a) for frame in window] for window, a in zip(entry["samples"], axes)]
            window = [reduce_samples([w[t] for w in windows], names) for t in range(len(windows[0]))]
            # The window continues the move from frame k, so its first frame is a delta to frame k.
            converted.append({"frame": k, "frames": encode(window, start=frames[k])})
        cancels[cancel] = converted
    return {
        "format_version": FORMAT_VERSION,
        "game": raw["game"],
        "game_version": raw["game_version"],
        "character": raw["character"],
        "opponent": raw["opponent"],
        "stage": raw["stage"],
        "move": raw["move"],
        "inputs": raw["inputs"],
        "cancel_window": raw["cancel_window"],
        "idle": raw["idle"],
        "points": names,
        "samples": [
            # The idle frame each sample's first recorded frame was on.
            {"idle_frame": s["frames"][0]["players"][0]["animation_frame"]} for s in raw["samples"]
        ],
        "frames": encode(frames),
        "cancels": cancels,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--recordings", default="recordings", help="raw recordings directory (default: %(default)s)")
    parser.add_argument("--public", default="public", help="website directory (default: %(default)s)")
    args = parser.parse_args()

    data_directory = os.path.join(args.public, "data")
    os.makedirs(data_directory, exist_ok=True)
    catalog = []
    written = set()
    raw_bytes = 0
    out_bytes = 0
    problems = 0
    for path in sorted(glob.glob(os.path.join(args.recordings, "*.json"))):
        with open(path) as file:
            raw = json.load(file)
        if raw.get("format_version") != RAW_FORMAT_VERSION:
            print(f"Skipping {path}: raw format {raw.get('format_version')}, expected {RAW_FORMAT_VERSION}.", file=sys.stderr)
            problems += 1
            continue
        try:
            converted = convert_recording(raw)
        except (BuildError, KeyError, IndexError) as error:
            print(f"Skipping {path}: {error}", file=sys.stderr)
            problems += 1
            continue
        file_name = f"{raw['game']}-{raw['game_version']}-{file_name_part(raw['character']['name'])}-{raw['move']}.json"
        out_path = os.path.join(data_directory, file_name)
        with open(out_path, "w") as file:
            json.dump(converted, file, separators=(",", ":"))
        written.add(file_name)
        raw_bytes += os.path.getsize(path)
        out_bytes += os.path.getsize(out_path)
        catalog.append(
            {
                "game": raw["game"],
                "game_version": raw["game_version"],
                "character_id": raw["character"]["id"],
                "character_name": raw["character"]["name"],
                "move": raw["move"],
                "frames": len(raw["inputs"]),
                "cancels": sorted(raw["cancels"]),
                "cancel_frames": sorted({e["frame"] for entries in raw["cancels"].values() for e in entries}),
                "cancel_window": raw["cancel_window"],
                "file_name": file_name,
            }
        )
    for name in os.listdir(data_directory):
        if name.endswith(".json") and name not in written:
            os.remove(os.path.join(data_directory, name))
    catalog.sort(key=lambda e: (e["game"], e["game_version"], e["character_name"], e["move"]))
    with open(os.path.join(args.public, "catalog.json"), "w") as file:
        json.dump(catalog, file, separators=(",", ":"))
    print(f"Wrote {len(catalog)} files: {raw_bytes / 1e6:.1f} MB of recordings became {out_bytes / 1e6:.1f} MB of data.")
    if problems:
        print(f"{problems} recordings were skipped, see above.", file=sys.stderr)


if __name__ == "__main__":
    main()
