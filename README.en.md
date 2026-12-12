# Real2Sim Debug

[中文](README.md) · [Download the skill](https://github.com/dexori/real2sim-skill/releases/latest/download/real2sim-debug.zip) · [Skill guide](skills/real2sim-debug/SKILL.md) · [Example data](examples/) · [Apache-2.0](LICENSE)

**A grasp works in simulation and misses on the robot. Where do the two runs first diverge?**

Real2Sim Debug pairs a **Codex skill** with **seven standalone Python checks** for robot manipulation. Give the agent a failed run and a reference to locate the first measurable difference, weigh possible explanations and design a matched retest. You can also run the checks directly on CSV or JSON files.

## A 16 mm difference that flips a decision

The online logger reports a gripper pad height of **16 mm**. The exported demonstration says **32 mm**. Both label the event as frame 3. Which value belongs in the quality check?

![A sustained close request starts at frame 3, at 32 mm. The third consecutive request confirms it at frame 5, at 16 mm.](docs/grasp-timing.svg)

Run this example with Python 3.10 or later. The script uses the standard library and runs without Codex, a GPU, a simulator or model weights.

```sh
git clone https://github.com/dexori/real2sim-skill.git
cd real2sim-skill
python3 skills/real2sim-debug/scripts/audit.py grasp examples/grasp.csv --hold 3
```

In the [synthetic trace](examples/grasp.csv), `--hold 3` requires three consecutive close requests. Frames are zero-indexed.

| Output field | Frame | Pad above target | Event |
|---|---:|---:|---|
| `first` | 1 | 80 mm | First request, interrupted at frame 2 |
| `sustained_start` | 3 | 32 mm | Start of the sustained request |
| `confirmed` | 5 | 16 mm | First time the three-frame condition can be confirmed |
| `half_feedback` | 6 | 14 mm | Measured closure first reaches 50% |

For a task that requires the pad to be within 25 mm above the target **at the start** of sustained closure, reject this demonstration. An online logger that backdates the frame index but stores the current height would accept it. Buffer the onset reading, store confirmation separately and replay the trace to check that both paths report 32 mm. The limit is specific to this example.

## Install in Codex

Run these commands from the repository root for a fresh installation. Check for local edits before replacing an existing copy.

```sh
dest="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$dest"
cp -R skills/real2sim-debug "$dest/"
```

Alternatively, extract the [standalone ZIP](https://github.com/dexori/real2sim-skill/releases/latest/download/real2sim-debug.zip) into the same skills directory. Check that the entry point is `real2sim-debug/SKILL.md`. The full repository includes the example data and tests. The skill guides are in Chinese and you can request replies in English.

Start a new Codex session in the repository and try this question.

```text
Use $real2sim-debug to compare examples/baseline.csv with examples/candidate.csv.
The candidate retries empty grasps. Did retries explain the increase from 3/6 to 4/6?
Show the gains and regressions by layout and propose a matched retest. Reply in English.
```

<details>
<summary>See the paired comparison</summary>

```sh
python3 skills/real2sim-debug/scripts/audit.py compare examples/baseline.csv examples/candidate.csv
```

| Layout | Baseline | Candidate | Retry triggered |
|---|---|---|---|
| L1 | Grasp failed | Success | Yes |
| L2 | Success | Carry failed | Yes |
| L4 | Placement failed | Success | No |

The other three outcomes were unchanged. The two trials that triggered a retry gained one success and lost one. The net improvement came from L4, where the retry never ran. **These results do not establish that retries helped.** Repeat L4 to estimate baseline variation, then toggle only the retry logic with fixed layouts and noise seeds. Check when the executed actions first diverge.

</details>

## Seven offline checks

| Command | What to look for |
|---|---|
| [`surface`](examples/surface.csv) | Compare visual, ray and settled probe heights at matched XY positions. An empty measurement is missing. `skip` marks an unscheduled point. |
| [`replay`](examples/replay.csv) | Compare initial offset, position error, windowed displacement error and optional XYZW rotation error. |
| [`grasp`](examples/grasp.csv) | Separate close requests from measured feedback. Use `--max-dt-s` on either trace check to reject time gaps. |
| [`norm`](examples/norm_stats.json) | Flag zero or narrow q01–q99 ranges and check which constant channels change in [observed samples](examples/samples.json). Identify padding before drawing conclusions. |
| [`policy`](examples/policy.json) | Freeze policy and noise. Compare paired translations over the executed window. The first letter selects images, the second selects state. R means real, S means simulated. Compute `SS−SR−RS+RR` before taking the interaction RMSE. |
| [`split`](examples/split.csv) | Give derivatives a common source ID. Add `--by-layout` to detect the example’s shared layout L2 across training and validation. |
| [`compare`](examples/candidate.csv) | Match the [baseline](examples/baseline.csv) by task, arm, layout, seed and protocol. Count gains and regressions. Set `triggered` to indicate whether the candidate intervention actually ran. |

```sh
A=skills/real2sim-debug/scripts/audit.py
python3 "$A" surface examples/surface.csv --tol-mm 5
python3 "$A" replay examples/replay.csv --steps 2 --tol-mm 5
python3 "$A" grasp examples/grasp.csv --hold 3 --max-dt-s 0.06
python3 "$A" norm examples/norm_stats.json --samples examples/samples.json --eps 1e-6 --min-width 1e-5
python3 "$A" policy examples/policy.json
python3 "$A" split examples/split.csv
python3 "$A" compare examples/baseline.csv examples/candidate.csv
```

## Bring your own data

Start with a single episode. For `replay`, export the real and simulated tool centre points in the same coordinate frame, aligned at each control instant. Use increasing timestamps in seconds and coordinates in metres.

```csv
t_s,real_x_m,real_y_m,real_z_m,sim_x_m,sim_y_m,sim_z_m
0.00,0.000,0,0,0.000,0,0.012
0.05,0.010,0,0,0.010,0,0.012
0.10,0.025,0,0,0.025,0,0.012
```

In the [full replay example](examples/replay.csv) the simulated point is consistently **12 mm** higher, yet the displacement residual over two steps is **0 mm**. A fixed offset cancels when measuring motion. Check the initial pose, tool offset and table height before retuning the controller.

The script reads local files and prints JSON. It does not align clocks, decode recordings, run a policy or control hardware. Exit code `0` means the calculation completed, `1` means `split` detected overlap, and `2` indicates invalid input or a read error. Missing evidence stays unknown. See the [field reference](skills/real2sim-debug/references/cli.md) for details.

## Test and contribute

```sh
python3 -m unittest discover -s tests -v
```

All fixtures are synthetic. Include a minimal shareable input, command, expected reading and actual reading in [bug reports](https://github.com/dexori/real2sim-skill/issues). Keep private recordings and credentials out of submissions.

Licensed under [Apache 2.0](LICENSE).
