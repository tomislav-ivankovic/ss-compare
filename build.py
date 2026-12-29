#!/usr/bin/env python3
"""Turns the raw recordings made by record.py into the website's data files.

Reads every recording in the input directory, moves it into the comparison coordinate system, rounds it,
delta-encodes it and writes public/data/<game>-<version>-<character>-<move>.json plus public/catalog.json.
See README.md for the output format.
"""

import argparse
import glob
import json
import math
import os
import re
import sys

FORMAT_VERSION = 1
POSITION_DIGITS = 1
ROTATION_DIGITS = 3
SIZE_DIGITS = 1
# The site only needs the colliders that have no hurt cylinder for the same body part.
WEB_COLLIDERS = ("neck", "lower_torso")


def axes_of(first_frame):
    """P2's root is the origin and P1's root lies on -X, both measured in the floor plane."""
    p1 = first_frame["players"][0]["root_position"]
    p2 = first_frame["players"][1]["root_position"]
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    length = math.hypot(dx, dy)
    if length < 1e-6:
        raise ValueError("Players are on top of each other in the first frame.")
    x_axis = (dx / length, dy / length)
    return {"origin": (p2[0], p2[1], first_frame["floor_z"]), "x_axis": x_axis, "angle": math.atan2(x_axis[1], x_axis[0])}


def transform_point(point, axes):
    ox, oy, oz = axes["origin"]
    cx, cy = axes["x_axis"]
    x, y, z = point[0] - ox, point[1] - oy, point[2] - oz
    # A rotation (not a reflection), so angles and the "0 = +X, pi/2 = +Y" convention survive.
    return [round(x * cx + y * cy, POSITION_DIGITS) + 0.0, round(-x * cy + y * cx, POSITION_DIGITS) + 0.0, round(z, POSITION_DIGITS) + 0.0]


def transform_rotation(rotation, axes):
    angle = rotation - axes["angle"]
    angle = math.atan2(math.sin(angle), math.cos(angle))
    return round(angle, ROTATION_DIGITS) + 0.0


def convert_frame(frame, axes):
    player = frame["players"][0]
    return {
        "anim": player["animation_id"],
        "frame": player["animation_frame"],
        "input": player["input"],
        "phase": player.get("move_phase"),
        "posture": player.get("posture"),
        "can_move": player.get("can_move"),
        "can_interact": player.get("can_interact"),
        "root": transform_point(player["root_position"], axes),
        "rot": transform_rotation(player["body_rotation"], axes),
        "cyl": {
            name: {
                "c": transform_point(value["cylinder"]["center"], axes),
                "r": round(value["cylinder"]["radius"], SIZE_DIGITS),
                "h": round(value["cylinder"]["half_height"], SIZE_DIGITS),
            }
            for name, value in player["hurt_cylinders"].items()
        },
        "col": {
            name: {"c": transform_point(value["center"], axes), "r": round(value["radius"], SIZE_DIGITS)}
            for name, value in player["player_colliders"].items()
            if name in WEB_COLLIDERS
        },
    }


def delta(previous, current):
    """Only the values of current that differ from previous. Lists (vectors) are compared as a whole."""
    result = {}
    for key, value in current.items():
        old = previous.get(key) if isinstance(previous, dict) else None
        if isinstance(value, dict) and isinstance(old, dict):
            nested = delta(old, value)
            if nested:
                result[key] = nested
        elif value != old or key not in previous:
            result[key] = value
    return result


def apply_delta(previous, change):
    result = dict(previous)
    for key, value in change.items():
        if isinstance(value, dict) and isinstance(previous.get(key), dict):
            result[key] = apply_delta(previous[key], value)
        else:
            result[key] = value
    return result


def encode_frames(frames):
    encoded = [frames[0]]
    for previous, current in zip(frames, frames[1:]):
        encoded.append(delta(previous, current))
    return encoded


def decode_frames(encoded):
    frames = [encoded[0]]
    for change in encoded[1:]:
        frames.append(apply_delta(frames[-1], change))
    return frames


def file_name_part(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def convert_recording(raw):
    samples = []
    cancels = {}
    decoded_samples = []
    for sample in raw["samples"]:
        axes = axes_of(sample["frames"][0])
        frames = [convert_frame(frame, axes) for frame in sample["frames"]]
        encoded = encode_frames(frames)
        if decode_frames(encoded) != frames:
            raise ValueError("Delta encoding did not round-trip.")
        decoded_samples.append((axes, frames))
        samples.append({"wait": sample["wait"], "idle_frame": sample["frames"][0]["players"][0]["animation_frame"], "frames": encoded})
    for cancel, entries in raw["cancels"].items():
        converted = []
        for entry in entries:
            k = entry["frame"]
            poses = []
            for (axes, frames), pose in zip(decoded_samples, entry["samples"]):
                reference = frames[min(k + 1, len(frames) - 1)]
                frame = convert_frame(pose, axes)
                change = delta(reference, frame)
                if apply_delta(reference, change) != frame:
                    raise ValueError("Cancel delta did not round-trip.")
                poses.append(change)
            converted.append({"frame": k, "samples": poses})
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
        "idle": raw["idle"],
        "samples": samples,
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
    for path in sorted(glob.glob(os.path.join(args.recordings, "*.json"))):
        with open(path) as file:
            raw = json.load(file)
        if raw.get("format_version") != 1:
            print(f"Skipping {path}: unknown format.", file=sys.stderr)
            continue
        try:
            converted = convert_recording(raw)
        except (ValueError, KeyError, IndexError) as error:
            print(f"Skipping {path}: {error}", file=sys.stderr)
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
                "samples": len(raw["samples"]),
                "cancels": sorted(raw["cancels"]),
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


if __name__ == "__main__":
    main()
