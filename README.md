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

**Samples.** Every move is recorded 5 times. The samples differ only in the frame of the character's idle animation
the move starts from: they are spread evenly over the first 120 frames (2 seconds) of the idle animation, or over the
whole animation when it is shorter. A character with a 70 frame idle animation starts the move on idle frames 1, 15,
29, 43 and 57, one with a 750 frame idle animation on 1, 25, 49, 73 and 97. So the spread between samples shows how
much a move depends on the point of the idle animation it starts from.

To get there, `record.py` pauses the game once the round has started and steps it frame by frame through the idle
animation, taking a save state right before each sample's start (slots 1 to 5). Every run restores its sample's save
state and starts the inputs right away, so no run waits in the idle animation and the data is reproducible. Each
recording is checked to start on the intended idle frame.

The first sample starts on idle frame 1, so the idle animation has to start again first. Usually it just loops, or
plays a variation before it comes back (Azucena in Tekken 8). Some characters switch to a variation that loops forever
(Raven in Tekken 8). Then player 1 holds d for 20 frames and stands back up, which starts the idle animation on
frame 1 in the same spot, the same way it starts after any move.

Most idle animations are 50 to 130 frame breathing loops, and all of them fit in the 120 frames. A few are much longer
(Law 750, Negan 1100, Lucky Chloe 1249 frames in Tekken 7) and only get to things like Lucky Chloe's dance after the
player has stood still for several seconds. Nobody sidesteps from there in a real match, so those parts are left out
(`--idle-window`).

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
| `--idle-window`   | 120                           | spread the samples over at most this many first idle frames    |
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

Recording is resumable: files that already exist in the current format, recorded with the same samples, idle window
and cancel window, are skipped, so a stopped run continues where it stopped. Other files are recorded again.
Recordings from before the samples had their own save states waited in the idle animation instead, spread over all
of it; they are kept when the whole idle animation fits in the idle window, since their samples are spread the same
way (from a different starting frame of the loop).
The game is paused while recording and put back to real time when the script ends or is stopped.
A move that fails is skipped with an error (and Irony's latest warnings) and recorded the next time the script runs.
A full game takes a few hours (about 2240 short tool assisted input runs per character, 70–200 ms each).

The recordings (`recordings/<game>-<version>-<character>-<move>.json`, about 14 MB per move) are big and mostly
gitignored. Only Jin's SSL from both games is kept in Git as an example. A recording contains the game version, the
character, opponent and stage, the inputs, the cancel and idle windows, the idle animation, the samples (`idle_frame` =
the idle frame the move starts from, `frames` = Irony frames reduced to the recorded fields) and the cancels (`cancels.b[i].frame` = k,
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
  format_version: 4, game: "t8", game_version: "3.03.06",
  character: { id, name }, opponent: { id, name }, stage: { id, name },
  move: "ssl", inputs: ["u", "", ...], cancel_window: 10,
  idle: { animation_id, total_frames },
  samples: [{ idle_frame }],                        // the idle frame each sample starts from
  points: ["head", "left_ankle", ...],             // the hurt cylinders, in the order of p and s
  frames: [Frame, Delta, Delta, ...],               // the move
  cancels: { b: [{ frame: k, frames: [Delta, ...] }], db: [...] }  // frames k + 1 ... k + window
}
Frame = {
  anim, frame, input, phase, posture, can_move, can_interact,  // "?" when the samples disagree
  rot,                 // mean body rotation, in 0.001 radians
  p: [x, y, z, sigma, x, y, z, sigma, ...],  // per point: mean skeleton point and the samples' standard deviation
  s: [radius, half_height, ...],              // per point: hurt cylinder size
  o: [height, ...]                            // per point: hurt cylinder center's height above the skeleton point
}
```

All numbers are integers: positions and sizes in 0.1 cm (Unreal Engine units are centimetres; divide by 10), rotations in 0.001 radians (divide by
1000).

**Samples** are reduced to one frame: positions are the mean over the samples, `sigma` is the root mean square
distance of the samples from that mean (the site draws 3 sigma), the rotation is the circular mean.

**Skeleton points.** Every hurt cylinder has a skeleton point. At the elbows, knees and ankles it is the player
collider's center, the joint. The hurt cylinder is usually centered on it, but the game can stretch a cylinder up or
down (Fahkumram's knee cylinders in Tekken 7 often reach 20.8 cm lower), so `o` stores how far the cylinder's center
is above its point; it is 0 almost always and then stored once. The other points are the hurt cylinder centers.

**Derived points.** The skeleton needs two points that have no hurt cylinder, and the character's root. In both games
they are fixed offsets of hurt cylinders, so they are not stored: neck = head − (0, 0, 12), lower torso =
upper torso − (0, 0, 6), root = lower torso. `build.py` checks for every frame of every recording that this holds and
that every hurt cylinder is straight above or below its point, and refuses a recording where it does not.

**Delta encoding.** The first frame of the move is complete. Every other frame (a Delta) only contains the keys that
changed since the previous frame. For `p` it contains the change of every number (add it to the previous frame's
`p`), because the points move only a little from frame to frame; for every other key it contains the new value. So
values that never change, like the cylinder sizes, are stored once. A cancel's first frame is a delta to the move's
frame k, the cancel frame. `build.py` checks that decoding gives back exactly what it encoded, so the only loss is the
rounding to 0.1 cm and 0.001 radians.

## Website

`public/index.html` is plain HTML, CSS and JavaScript with [three.js](https://threejs.org) loaded from a CDN, no build
step. Serve the `public` directory with any static web server, for example `python3 -m http.server -d public`.
Pushing to `master` deploys it to GitHub Pages (`.github/workflows/pages.yml`).

- Each compared item is a row with its own color and dropdowns for game, character, move and cancel.
  Changing one dropdown keeps the rest, so going from T8 Jin SSL to T7 Jin SSL, or from SSL to its b cancel, is one click.
  *+ Add* copies the last row. The search box adds a row by typing (for example `t7 lee swr db`).
- The 3D view shows the mean of the samples: hurt cylinders, a skeleton, a translucent 3σ skeleton for the spread
  between samples, and a 100 unit rotation indicator at the root. The legend shows animation, input and so on for the
  shown frame (`?` when the samples disagree), the angle around the opponent, how far the character is to the left or right of the line between the players'
  starting positions (Sideways), the distance to the opponent, and where the cancel is.
- The Cancel slider under the frame slider picks the move frame the cancel is pressed on, for every row with a cancel
  (keys `[` and `]`); it is disabled while no row has one. The frame slider then shows those rows' move up to that
  frame, the 10 frames after the cancel and then holds the last one, so a cancel compares frame by frame with any
  other row, including the same move without the cancel.
- Rows can be hidden and mirrored on the Y axis, so left and right moves can be compared as if they went the same way.
- Views: the orbiting 3D view, and orthographic Top (the player at the top, sides as in Front), Front (from the opponent) and Side (from the player's right)
  views (keys 1–4).
- Measure (M): click two points to measure the distance between them in cm, with its forward, sideways and height
  parts. A click snaps to a joint, a root or the opponent when one is near the cursor, otherwise it lands on the floor
  (3D) or on the view plane (Top, Front, Side, where distances are measured as seen).
- The comparison is kept in the URL, so a link shows the same comparison.
