# SS Compare

A single page web application for comparing the sideways movement of different characters in Tekken 7 and Tekken 8:
sidesteps, sidewalks, and b / db cancels of both on every frame.

All data is captured with [Irony](https://github.com/tomislav-ivankovic/Irony), with no human input:
a script drives Irony's MCP server, which goes to practice mode, plays frame-perfect tool assisted input and
reads back the recorded frames.

## What is recorded

For every character of the game (DLC included), against an idle Jin, from the default practice position
(Tekken 8: Coliseum of Fate, Tekken 7: Infinite Azure):

| Move | Input                                  | Frames |
|------|----------------------------------------|--------|
| SSL  | `u`, then nothing                      | 43     |
| SSR  | `d`, then nothing                      | 43     |
| SWL  | `u`, nothing, then `u` held            | 70     |
| SWR  | `d`, nothing, then `d` held            | 70     |

**Samples.** Every move is recorded 5 times. The samples differ only in when the move starts:
they are spread evenly over one cycle of the character's idle animation (a character with a 70 frame idle animation
starts the move after 0, 14, 28, 42 and 56 idle frames). So the spread between samples shows how much a move depends
on the idle animation it starts from. Every sample starts from the same save state, so the data is reproducible.

**Cancels.** For every frame k of every move (k ≥ 1) and every sample, the move is played again, but from frame k on
the input is replaced with `b` (or `db`) and held, like a player who blocks. The game needs one frame to turn the input
into a change of animation, and then crossfades the body from the old pose into the new one over about 10 frames
(measured in Tekken 7: a held db reaches its crouch 8–10 frames after the input, whatever the frame and character).
So the 10 frames after the input, k + 1 to k + 10, are recorded. A held b never stands still: it walks backwards.

**Per frame:** animation ID and frame, input, move phase, posture, can move / can interact, root position, body
rotation, hurt cylinders and player colliders of the moving character, plus the opponent's root position.

## Coordinate system

Each sample's first frame defines the coordinate system used for that whole sample (and its cancels):

- The opponent's root is the origin, at floor height.
- The moving character's root is on the -X axis, so the character starts facing +X.
- The transformation is a rotation, so distances and angles are preserved.
- Rotation 0 points towards +X and pi/2 towards +Y.
- The axes are Unreal Engine's: Z is up and the space is left-handed (looking down, +Y is to the right of +X).

The root position is the game's own reference point for a character. It is used for the centroid: the rotation
indicator starts there and the *Angle* in the legend is the angle between `[-1, 0, 0]` and the vector from the origin
to the root (both in the floor plane).

## Recording

Needs Python 3 (standard library only) and the game running with Irony injected and its MCP server enabled
(Irony settings → MCP Server; Tekken 7 listens on port 33137, Tekken 8 on 33138). The game can be anywhere offline,
the script navigates the menus itself. Don't touch the game while it records. Save state slot 1 is overwritten.

```bash
python3 record.py --game t8                 # everything for Tekken 8
python3 record.py --game t7                 # everything for Tekken 7
python3 record.py --game t8 --dry-run       # only print how many runs that is
python3 record.py --game t8 --characters jin,kazuya --moves ssl,ssr --samples 3 --cancels none
```

| Argument          | Default                       | Meaning                                                        |
|-------------------|-------------------------------|----------------------------------------------------------------|
| `--game`          | required                      | `t7` or `t8`                                                   |
| `--port`          | 33137 (t7), 33138 (t8)        | Irony's MCP server port                                        |
| `--characters`    | every regular character       | comma separated names or IDs                                   |
| `--moves`         | `ssl,ssr,swl,swr`             | moves to record                                                |
| `--samples`       | 5                             | samples spread over the idle animation                         |
| `--cancels`       | `b,db`                        | cancels to record, or `none`                                   |
| `--cancel-frames` | `1-` (every frame)            | move frames to cancel on: `1-`, `1-10` or `1,5,9`              |
| `--cancel-window` | 10                            | frames recorded after each cancel input                        |
| `--ss-length`     | 43                            | sidestep frames                                                |
| `--sw-length`     | 70                            | sidewalk frames                                                |
| `--stage`         | Coliseum of Fate / Inf. Azure | stage name or ID                                               |
| `--opponent`      | JIN                           | opponent name or ID                                            |
| `--out`           | `recordings`                  | output directory                                               |
| `--force`         | off                           | re-record files that already exist                             |
| `--dry-run`       | off                           | only print what would be recorded                              |

Recording is resumable: files that already exist in the current format, with the same samples and cancel window, are
skipped, so a stopped run continues where it stopped. Older files are recorded again.
A move that fails is skipped with an error (and Irony's latest warnings) and recorded the next time the script runs.
A full game takes a few hours (about 2240 short tool assisted input runs per character, 70–200 ms each).

The recordings (`recordings/<game>-<version>-<character>-<move>.json`, about 14 MB per move) are big and mostly
gitignored. Only Jin's SSL from both games is kept in Git as an example. A recording contains the game version, the
character, opponent and stage, the inputs, the cancel window, the idle animation, the samples (`wait` = idle frames
before the move, `frames` = Irony frames reduced to the recorded fields) and the cancels (`cancels.b[i].frame` = k,
`samples` = for each sample, the frames k + 1 to k + window).

## Building the website data

```bash
python3 build.py
```

Converts every recording into the coordinate system above, reduces the samples to their mean and standard deviation
and writes `public/data/<game>-<version>-<character>-<move>.json` plus the list of them, `public/catalog.json`.
Data files that no longer have a recording are removed. The output of a newer game version gets a new file name, and
the site offers a version dropdown once a game has more than one version.

### Data format

```js
{
  format_version: 3, game: "t8", game_version: "3.03.06",
  character: { id, name }, opponent: { id, name }, stage: { id, name },
  move: "ssl", inputs: ["u", "", ...], cancel_window: 10,
  idle: { animation_id, animation_frame, total_frames },
  samples: [{ wait, idle_frame }],                  // how each sample started
  points: ["head", "left_ankle", ...],             // the hurt cylinders, in the order of p and s
  frames: [Frame, Delta, Delta, ...],               // the move
  cancels: { b: [{ frame: k, frames: [Delta, ...] }], db: [...] }  // frames k + 1 ... k + window
}
Frame = {
  anim, frame, input, phase, posture, can_move, can_interact,  // "?" when the samples disagree
  rot,                 // mean body rotation, in 0.001 radians
  p: [x, y, z, sigma, x, y, z, sigma, ...],  // per point: mean hurt cylinder center and the samples' standard deviation
  s: [radius, half_height, ...]               // per point: hurt cylinder size
}
```

All numbers are integers: positions and sizes in 0.1 units (divide by 10), rotations in 0.001 radians (divide by
1000).

**Samples** are reduced to one frame: positions are the mean over the samples, `sigma` is the root mean square
distance of the samples from that mean (the site draws 3 sigma), the rotation is the circular mean.

**Derived points.** The skeleton needs two points that have no hurt cylinder, and the character's root. In both games
they are fixed offsets of hurt cylinders, so they are not stored: neck = head − (0, 0, 12), lower torso =
upper torso − (0, 0, 6), root = lower torso. The player colliders at the elbows, knees and ankles are exactly the hurt
cylinder centers. `build.py` checks all of this for every frame of every recording and refuses a recording where it
does not hold.

**Delta encoding.** The first frame of the move is complete. Every other frame (a Delta) only contains the keys that
changed since the previous frame. For `p` it contains the change of every number (add it to the previous frame's
`p`), because the points move only a little from frame to frame; for every other key it contains the new value. So
values that never change, like the cylinder sizes, are stored once. A cancel's first frame is a delta to the move's
frame k, the cancel frame. `build.py` checks that decoding gives back exactly what it encoded, so the only loss is the
rounding to 0.1 units and 0.001 radians.

## Website

`public/index.html` is plain HTML, CSS and JavaScript with [three.js](https://threejs.org) loaded from a CDN, no build
step. Serve the `public` directory with any static web server, for example `python3 -m http.server -d public`.
Pushing to `master` deploys it to GitHub Pages (`.github/workflows/pages.yml`).

- Each compared item is a row with its own color and dropdowns for game, character, move and cancel.
  Changing one dropdown keeps the rest, so going from T8 Jin SSL to T7 Jin SSL, or from SSL to its b cancel, is one click.
  *+ Add* copies the last row. The search box adds a row by typing (for example `t7 lee swr db`).
- The 3D view shows the mean of the samples: hurt cylinders, a skeleton, a translucent 3σ skeleton for the spread
  between samples, and a 100 unit rotation indicator at the root. The legend shows animation, input and so on for the
  shown frame (`?` when the samples disagree), the angle and distance to the opponent, and where the cancel is.
- A row with a cancel also picks the frame the cancel is pressed on. The frame slider then shows the move up to that
  frame, the 10 frames after the cancel and then holds the last one, so a cancel compares frame by frame with any
  other row, including the same move without the cancel.
- Rows can be hidden and mirrored on the Y axis, so left and right moves can be compared as if they went the same way.
- The comparison is kept in the URL, so a link shows the same comparison.
