#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Read-only Real2Sim checks for aligned, single-episode traces and evaluation tables."""

import argparse
import csv
import json
import math
import sys
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def number(value, label):
    require(type(value) in (int, float, str), f"{label} must be numeric")
    try:
        value = float(value)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"{label} must be numeric") from exc
    require(math.isfinite(value), f"{label} must be finite")
    return value


def flag(value, label):
    require(value in ("0", "1"), f"{label} must be 0 or 1")
    return int(value)


def array(data, label):
    require(isinstance(data, list) and data, f"{label} must be a non-empty array")
    return data


def vector(data, size, label):
    require(len(array(data, label)) == size, f"{label} must have {size} components")
    return [number(v, label) for v in data]


def read_json(path):
    def unique(items):
        result = {}
        for key, value in items:
            require(key not in result, f"duplicate JSON key {key!r}")
            result[key] = value
        return result

    def reject(token):
        raise ValueError(f"invalid JSON number {token}")

    return json.loads(
        path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique, parse_constant=reject
    )


def rows(path, fields):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        columns = [c.strip() for c in next(reader, [])]
        require(
            columns and all(columns) and len(set(columns)) == len(columns),
            "expected a CSV header with unique, non-empty names",
        )
        missing = set(fields) - set(columns)
        require(not missing, f"missing columns {sorted(missing)}")
        result = []
        for row in reader:
            require(len(row) == len(columns), f"wrong column count at line {reader.line_num}")
            result.append(dict(zip(columns, (v.strip() for v in row), strict=True)))
        require(result, "empty CSV data")
        return result


def summary(values):
    """Linear interpolation at (n - 1) * p. Keep the sample count visible."""
    values = sorted(values)
    if not values:
        return None

    def quantile(p):
        x = (len(values) - 1) * p
        lo, hi = math.floor(x), math.ceil(x)
        return values[lo] + (x - lo) * (values[hi] - values[lo])

    return dict(n=len(values), min=values[0], p50=quantile(0.5), p95=quantile(0.95), max=values[-1])


def xyz(prefix):
    return [f"{prefix}_{axis}_m" for axis in "xyz"]


def trace(args, fields):
    data = rows(args.input, ["t_s", *fields])
    if "episode_id" in data[0]:
        ids = {r["episode_id"] for r in data}
        require(len(ids) == 1 and "" not in ids, "supply one episode at a time")
    times = [number(r["t_s"], f"t_s[{i}]") for i, r in enumerate(data)]
    gaps = [v - u for u, v in pairwise(times)]
    for i, dt in enumerate(gaps, 1):
        require(dt > 0, f"time must increase at frame {i}")
        if args.max_dt_s is not None:
            require(dt <= args.max_dt_s + 1e-12, f"time gap before frame {i}")
    return data, times, summary(gaps)


def point(row, prefix):
    return [number(row[key], key) for key in xyz(prefix)]


def diff(x, y):
    return [a - b for a, b in zip(x, y, strict=True)]


def quaternion(row, prefix):
    q = [number(row[key], key) for key in (f"{prefix}_q{c}" for c in "xyzw")]
    length = math.hypot(*q)
    require(length > 0 and math.isfinite(length), f"invalid {prefix} quaternion")
    return [c / length for c in q], abs(length - 1)


def above(value, limit):
    # A subtraction of two metre coordinates can cross an exact mm boundary by an ulp.
    return value > limit and not math.isclose(value, limit, rel_tol=0, abs_tol=1e-10)


def surface(args):
    data = rows(args.input, ["point_id", "x_m", "y_m", "ref_z_m"])
    channels = [k for k in ("visual", "ray", "contact") if f"{k}_z_m" in data[0]]
    require(channels, "supply visual_z_m, ray_z_m or contact_z_m")
    points = {}
    measured = {k: {} for k in channels}
    attempted = Counter()
    for row in data:
        key = row["point_id"]
        require(key and key not in points, "expected a unique, non-empty point_id")
        points[key] = dict(
            point_id=key, x_m=number(row["x_m"], "x_m"), y_m=number(row["y_m"], "y_m")
        )
        ref = number(row["ref_z_m"], "ref_z_m")
        for channel in channels:
            value = row[f"{channel}_z_m"]
            if value == "skip":
                continue
            attempted[channel] += 1
            if value != "":
                measured[channel][key] = 1000 * (number(value, f"{channel}_z_m") - ref)

    result = {}
    for name, errors in measured.items():
        worst = max(errors, key=lambda k: abs(errors[k])) if errors else None
        row = dict(
            attempted=attempted[name],
            valid=len(errors),
            missing=attempted[name] - len(errors),
            skipped=len(points) - attempted[name],
            signed_mm=summary(errors.values()),
            absolute_mm=summary(map(abs, errors.values())),
            worst=None if worst is None else dict(**points[worst], error_mm=errors[worst]),
        )
        if args.tol_mm is not None:
            row["outside"] = sum(above(abs(v), args.tol_mm) for v in errors.values())
            row["within"] = len(errors) - row["outside"]
        result[name] = row
    out = dict(points=len(points), tol_mm=args.tol_mm, channels=result)
    if "ray" in measured and "contact" in measured:
        ray, contact = measured["ray"], measured["contact"]
        out["contact_minus_ray_mm"] = summary(
            contact[k] - ray[k] for k in contact.keys() & ray.keys()
        )
    return out


def replay(args):
    data, times, dt = trace(args, xyz("real") + xyz("sim"))
    h = args.steps
    require(h < len(data), "need more frames than --steps")
    errors = [diff(point(r, "sim"), point(r, "real")) for r in data]
    distances = [1000 * math.hypot(*e) for e in errors]
    windows = range(len(data) - h)
    out = dict(
        frames=len(data),
        dt_s=dt,
        steps=h,
        initial_offset_mm=[v * 1000 for v in errors[0]],
        position_mm=summary(distances),
        window_ms=summary(1000 * (times[i + h] - times[i]) for i in windows),
        motion_residual_mm=summary(1000 * math.dist(errors[i + h], errors[i]) for i in windows),
    )
    if args.tol_mm is not None:
        out["tol_mm"] = args.tol_mm
        out["first_above"] = next(
            (
                dict(frame=i, t_s=times[i], error_mm=v)
                for i, v in enumerate(distances)
                if above(v, args.tol_mm)
            ),
            None,
        )
    keys = {f"{p}_q{c}" for p in ("real", "sim") for c in "xyzw"}
    if keys.intersection(data[0]):
        require(keys.issubset(data[0]), "supply both complete xyzw quaternions")
        angles, deviations = [], []
        for row in data:
            u, du = quaternion(row, "real")
            v, dv = quaternion(row, "sim")
            # Choose the equivalent hemisphere, then use the stable chord formula.
            chord = min(math.dist(u, v), math.dist(u, [-x for x in v]))
            angle = 4 * math.asin(min(1, chord / 2))
            angles.append(math.degrees(angle))
            deviations.extend((du, dv))
        out.update(rotation_deg=summary(angles), max_quaternion_norm_error=max(deviations))
    return out


def grasp(args):
    data, times, dt = trace(args, ["close_cmd", *xyz("pad"), *xyz("target")])
    pads = [point(r, "pad") for r in data]
    targets = [point(r, "target") for r in data]
    requests = [flag(r["close_cmd"], "close_cmd") for r in data]
    first = next((i for i, closed in enumerate(requests) if closed), None)
    streak, start, confirm, half = 0, None, None, None
    for i, closed in enumerate(requests):
        streak = streak + 1 if closed else 0
        if streak == args.hold and confirm is None:
            start, confirm = i + 1 - streak, i
    feedback = "closure" in data[0]
    if feedback:
        for i, row in enumerate(data):
            closure = number(row["closure"], "closure")
            require(0 <= closure <= 1, "closure must be a fraction in [0,1]")
            if half is None and closure >= 0.5 and first is not None and i >= first:
                half = i

    def event(i):
        if i is None:
            return None
        dx, dy, dz = diff(pads[i], targets[i])
        speed = None if i == 0 else math.dist(pads[i], pads[i - 1]) / (times[i] - times[i - 1])
        return dict(
            frame=i,
            t_s=times[i],
            dz_mm=1000 * dz,
            xy_mm=1000 * math.hypot(dx, dy),
            distance_mm=1000 * math.hypot(dx, dy, dz),
            speed_m_s=speed,
        )

    end = first + 1 if first is not None else len(data)
    closest = min(range(end), key=lambda i: math.dist(pads[i], targets[i]))
    return dict(
        frames=len(data),
        dt_s=dt,
        hold=args.hold,
        feedback_available=feedback,
        starts_closed=bool(requests[0]),
        first=event(first),
        sustained_start=event(start),
        confirmed=event(confirm),
        half_feedback=event(half),
        closest_until_first=event(closest),
    )


def norm(args):
    stats = read_json(args.input)
    require(isinstance(stats, dict), "expected an object of feature statistics")
    stats = stats.get("norm_stats", stats)
    require(isinstance(stats, dict) and stats, "empty norm_stats")
    samples = read_json(args.samples) if args.samples else {}
    require(isinstance(samples, dict) and (not args.samples or samples), "empty sample object")
    require(samples.keys() <= stats.keys(), "sample feature missing from statistics")
    result = {}
    for name, values in stats.items():
        require(
            isinstance(values, dict) and {"q01", "q99"} <= values.keys(),
            f"expected q01 and q99 arrays for {name}",
        )
        n = len(array(values["q01"], f"{name}.q01"))
        lo = vector(values["q01"], n, f"{name}.q01")
        hi = vector(values["q99"], n, f"{name}.q99")
        widths = diff(hi, lo)
        require(min(widths) >= 0, f"{name} contains q99 below q01")
        flat = [i for i, w in enumerate(widths) if w == 0]
        narrow = [i for i, w in enumerate(widths) if 0 < w <= args.min_width]
        row = dict(widths=widths, zero_dims=flat, narrow_dims=narrow, samples=0)
        if name in samples:
            observed = [vector(v, n, name) for v in array(samples[name], name)]
            row["samples"] = len(observed)
            row["max_outside"] = [
                max(max(lo[i] - v[i], v[i] - hi[i], 0) for v in observed) for i in range(n)
            ]
            row["changed_zero_dims"] = [i for i in flat if row["max_outside"][i] > 0]
            if args.eps is not None:
                row["peak_abs_normalized"] = [
                    max(abs(2 * (v[i] - lo[i]) / (w + args.eps) - 1) for v in observed)
                    for i, w in enumerate(widths)
                ]
        result[name] = row
    return dict(min_width=args.min_width, eps=args.eps, features=result)


def policy(args):
    anchors = array(read_json(args.input), "anchors")
    seen = set()
    scores = defaultdict(list)
    windows = []
    for anchor in anchors:
        require(isinstance(anchor, dict), "expected an anchor object")
        ident = anchor.get("id")
        require(
            isinstance(ident, str) and ident.strip() and ident not in seen,
            "provide a unique string id per anchor",
        )
        seen.add(ident)
        keys = {"rr", "sr", "rs", "ss"}
        require(keys <= anchor.keys(), f"{ident} needs rr, sr, rs and ss")
        steps, start = anchor.get("steps"), anchor.get("start", 0)
        require(
            type(steps) is int and steps > 0 and type(start) is int and start >= 0,
            f"invalid start or steps at {ident}",
        )
        chunks = {k: [vector(x, 3, k) for x in array(anchor[k], k)] for k in keys}
        require(
            len({len(chunk) for chunk in chunks.values()}) == 1,
            f"unmatched chunk lengths at {ident}",
        )
        require(start + steps <= len(chunks["rr"]), f"incomplete window at {ident}")
        windows.append(steps)
        distances = defaultdict(list)
        for i in range(start, start + steps):
            rr, sr, rs, ss = (chunks[k][i] for k in ("rr", "sr", "rs", "ss"))
            distances["image"].append(math.dist(sr, rr))
            distances["state"].append(math.dist(rs, rr))
            distances["image_and_state"].append(math.dist(ss, rr))
            distances["interaction"].append(math.dist(diff(ss, sr), diff(rs, rr)))
        for key, values in distances.items():
            scores[key].append(1000 * math.hypot(*values) / math.sqrt(steps))
    return dict(
        anchors=len(anchors),
        steps=summary(windows),
        translation_rmse_mm={k: summary(v) for k, v in scores.items()},
    )


def split(args):
    fields = ["episode_id", "source_id", "task", "arm", "split"]
    group_keys = ["source_id"]
    if args.by_layout:
        fields.append("layout_id")
        group_keys.append("layout_id")
    data = rows(args.input, fields)
    ids, groups, counts = set(), defaultdict(set), Counter()
    for row in data:
        require(all(row[k] for k in fields), "empty manifest field")
        require(row["episode_id"] not in ids, "duplicate episode_id")
        ids.add(row["episode_id"])
        for key in group_keys:
            groups[key, row[key]].add(row["split"])
        counts[row["split"], row["task"], row["arm"]] += 1
    leaks = [
        dict(key=key, value=value, splits=sorted(parts))
        for (key, value), parts in sorted(groups.items())
        if len(parts) > 1
    ]
    n_parts = len({row["split"] for row in data})
    return dict(
        episodes=len(ids),
        sources=sum(k == "source_id" for k, _ in groups),
        splits=n_parts,
        checked=group_keys,
        overlaps=leaks,
        disjoint=None if n_parts == 1 else not leaks,
        counts=[dict(split=s, task=t, arm=a, n=n) for (s, t, a), n in sorted(counts.items())],
    )


PAIR_KEYS = ("task", "arm", "layout_id", "seed", "protocol")


def evaluation_table(path):
    result = {}
    for row in rows(path, [*PAIR_KEYS, "success", "first_failure"]):
        key = tuple(row[k] for k in PAIR_KEYS)
        require(all(key), "empty pair identifier")
        require(key not in result, f"duplicate trial {key!r}")
        passed = flag(row["success"], "success")
        require(
            bool(row["first_failure"]) != bool(passed),
            "first_failure must be empty for success and populated for failure",
        )
        triggered = flag(row["triggered"], "triggered") if "triggered" in row else None
        result[key] = (passed, row["first_failure"], triggered)
    return result


def compare(args):
    old, new = evaluation_table(args.baseline), evaluation_table(args.candidate)
    only_old, only_new = sorted(old.keys() - new.keys()), sorted(new.keys() - old.keys())
    require(
        not only_old and not only_new,
        f"unmatched trials, baseline only {only_old[:3]!r}, candidate only {only_new[:3]!r}",
    )
    changes, groups = [], defaultdict(list)
    for key in sorted(old):
        a, b = old[key], new[key]
        groups[key[0], key[1], key[4]].append(key)
        if a[0] != b[0]:
            changes.append(
                {
                    **dict(zip(PAIR_KEYS, key, strict=True)),
                    "change": "gain" if b[0] else "loss",
                    "failure": a[1] or b[1],
                    "candidate_triggered": b[2],
                }
            )

    def totals(keys):
        def count(table):
            return dict(
                success=sum(table[k][0] for k in keys),
                first_failure=dict(Counter(table[k][1] for k in keys if not table[k][0])),
            )

        return dict(
            n=len(keys),
            baseline=count(old),
            candidate=count(new),
            gains=sum(new[k][0] > old[k][0] for k in keys),
            losses=sum(new[k][0] < old[k][0] for k in keys),
        )

    strata = [dict(task=t, arm=a, protocol=p, **totals(keys)) for (t, a, p), keys in groups.items()]
    out = dict(overall=totals(old), groups=strata, changes=changes)
    if next(iter(new.values()))[2] is not None:
        out["by_candidate_trigger"] = {
            label: totals([k for k in old if new[k][2] == value])
            for value, label in enumerate(("inactive", "active"))
        }
    return out


def positive_int(raw):
    value = int(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return value


def nonnegative(raw):
    value = float(raw)
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("expected a finite, nonnegative number")
    return value


def positive(raw):
    value = nonnegative(raw)
    if value == 0:
        raise argparse.ArgumentTypeError("expected a positive number")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    def command(function, description):
        p = sub.add_parser(function.__name__, help=description, description=description)
        p.set_defaults(run=function)
        if function is not compare:
            p.add_argument("input", type=Path)
        if function in (replay, grasp):
            p.add_argument("--max-dt-s", type=positive, help="reject longer frame gaps")
        return p

    p = command(surface, "Compare surface heights and coverage at matched XY probes in a CSV.")
    p.add_argument(
        "--tol-mm", type=nonnegative, help="count measured absolute errors above this limit"
    )
    p = command(replay, "Measure paired pose and displacement errors in one CSV trace.")
    p.add_argument(
        "--steps", type=positive_int, required=True, help="window length in frame intervals"
    )
    p.add_argument(
        "--tol-mm", type=nonnegative, help="report first position error above this value"
    )
    p = command(grasp, "Locate first, sustained and confirmed closure events in one CSV trace.")
    p.add_argument("--hold", type=positive_int, required=True, help="consecutive close requests")
    p = command(norm, "Inspect q01 and q99 widths in a statistics JSON file.")
    p.add_argument("--samples", type=Path, help="JSON arrays of observations in native units")
    p.add_argument(
        "--min-width",
        type=nonnegative,
        default=0.0,
        help="flag positive widths at or below this value",
    )
    p.add_argument("--eps", type=positive, help="simulate 2*(x-q01)/(width+eps)-1 with --samples")
    command(policy, "Compare four frozen-policy translations over executed JSON windows.")
    p = command(split, "Find shared sources across splits in a manifest CSV.")
    p.add_argument(
        "--by-layout", action="store_true", help="also require globally disjoint layouts"
    )
    p = command(compare, "Pair two evaluation CSVs and count gains and regressions.")
    p.add_argument("baseline", type=Path)
    p.add_argument("candidate", type=Path)
    args = parser.parse_args()
    if args.command == "norm" and args.eps is not None and not args.samples:
        parser.error("--eps requires --samples")
    try:
        report = args.run(args)
        print(
            json.dumps(
                {"check": args.command, **report}, indent=2, ensure_ascii=False, allow_nan=False
            )
        )
    except (OSError, ValueError, csv.Error, OverflowError, RecursionError) as exc:
        parser.error(str(exc))
    return 1 if report.get("overlaps") else 0


if __name__ == "__main__":
    sys.exit(main())
