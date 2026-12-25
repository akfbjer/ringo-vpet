"""Replay real recordings through the live recognizer and measure its latency.

Usage::

    PYTHONPATH=src python tools/latency.py <model.npz> <session> \
        [latency|negatives|both] [detail] [inference_interval=0.05] [debounce=0.05] \
        [negative_limit=10]

The recognizer is fed one sample at a time, exactly as ``recognize`` does.
Positive trials get a rest pre-roll taken from the *quietest* stretch of a real
negative recording of the same session (so the buffer is already full when the
gesture starts, as it is on a live ring) and the clock starts at the cue: events
that fire during the pre-roll are ignored but keep driving the recognizer state,
because that is what would happen live.  Negative trials are replayed raw, with
no pre-roll, and every event they produce is a false activation.
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ring.apps.vpet import dl_data                      # noqa: E402
from ring.apps.vpet.gestures import Model, RATE, WINDOW, StreamRecognizer  # noqa: E402

FOLDER = Path(__file__).resolve().parents[1] / "data" / "vpet_full"


def energy(values):
    """Movement energy per sample: gyroscope magnitude plus a little acceleration."""
    return np.linalg.norm(values[:, 3:], axis=1) + .1 * np.linalg.norm(values[:, :3], axis=1)


def anchors(times, values):
    strength = energy(values)
    peak = float(times[int(np.argmax(strength))])
    onset = None
    for stamp, value in zip(times, strength):
        if value >= .25 * strength.max():
            onset = float(stamp)
            break
    return peak, onset


def pre_roll(trials, session, need):
    """The quietest ``need``-second stretch available in this session's negatives."""
    best, best_score = [], None
    for trial in trials:
        if trial["session"] != session:
            continue
        times, values = trial["times"], trial["values"]
        strength = energy(values)
        span = float(times[-1] - times[0])
        for start in np.arange(0.0, max(0.0, span - need), .25):
            keep = (times >= times[0] + start) & (times <= times[0] + start + need)
            if int(keep.sum()) < need * RATE * .7:
                continue
            score = float(np.mean(strength[keep]))
            if best_score is None or score < best_score:
                best_score = score
                best = [(float(t), v) for t, v in zip(times[keep], values[keep])]
    return best


def items_for(trial, roll):
    items = []
    first = float(trial["times"][0])
    for index, (_, value) in enumerate(roll):
        stamp = first - .02 - (len(roll) - index) * (1.0 / RATE)
        items.append(dict(type="imu", timestamp=stamp, acc=value[:3].tolist(),
                          gyr=value[3:].tolist()))
    for stamp, value in zip(trial["times"], trial["values"]):
        items.append(dict(type="imu", timestamp=float(stamp), acc=value[:3].tolist(),
                          gyr=value[3:].tolist()))
    return items


def positives(model, session, window, overrides):
    trials = dl_data.load_trials(FOLDER, window=window)
    held = [t for t in trials if t["session"] == session]
    negative = [t for t in held if t["label"] == "negative"]
    roll = pre_roll(negative, session, window + .2)
    rows, missed = [], 0
    for trial in sorted(held, key=lambda t: t["path"]):
        if trial["label"] == "negative":
            continue
        peak, onset = anchors(trial["times"], trial["values"])
        cue = trial["cue_time"]
        started = float(cue) if cue is not None else float(trial["times"][0])
        event, recognizer = None, StreamRecognizer(model, **overrides)
        for item in items_for(trial, roll):
            candidate = recognizer.push(item)
            if candidate is None or candidate["timestamp"] < started:
                continue
            event = candidate
            break
        if event is None:
            missed += 1
            rows.append(dict(file=Path(trial["path"]).name, label=trial["label"], fired=False))
            continue
        stamped = float(event["timestamp"])
        rows.append(dict(file=Path(trial["path"]).name, label=trial["label"], fired=True,
                         since_cue=None if cue is None else round(stamped - cue, 3),
                         since_onset=round(stamped - onset, 3) if onset is not None else None,
                         since_peak=round(stamped - peak, 3)))
    return rows, missed


def negatives(model, session, window, overrides, limit):
    trials = [t for t in dl_data.load_trials(FOLDER, window=window)
              if t["session"] == session and t["label"] == "negative"]
    available = len(trials)
    events, fired = 0, 0
    for trial in sorted(trials, key=lambda t: t["path"])[:limit]:
        recognizer, count = StreamRecognizer(model, **overrides), 0
        for item in items_for(trial, []):
            if recognizer.push(item):
                count += 1
        events += count
        fired += 1 if count else 0
    return events, fired, min(limit, available), available


def infer_cost(model, samples, repeats=200):
    prepared = None
    for _ in range(20):
        prepared = model.prepare(samples)
    if prepared is None:
        return None
    started = time.perf_counter()
    for _ in range(repeats):
        model.predict(prepared)
    return (time.perf_counter() - started) / repeats * 1000


def main():
    model_path, session = sys.argv[1], sys.argv[2]
    detail = "detail" in sys.argv[3:]
    mode = "both"
    for word in ("latency", "negatives"):
        if word in sys.argv[3:]:
            mode = word
    overrides = {}
    for extra in sys.argv[3:]:
        if "=" not in extra:
            continue
        key, _, value = extra.partition("=")
        if key == "negative_limit":
            overrides[key] = int(float(value))
        else:
            overrides[key] = float(value)
    limit = overrides.pop("negative_limit", 10)
    model = Model.load(model_path)
    window = float(getattr(model, "window", WINDOW))
    summary = dict(model=Path(model_path).name, session=session, window=window,
                   inference_interval=overrides.get("inference_interval", .05),
                   debounce=overrides.get("debounce", .05))
    rows = []
    if mode in ("latency", "both"):
        rows, missed = positives(model, session, window, overrides)
        positive = [r for r in rows if r["fired"]]
        cues = [r["since_cue"] for r in positive if r["since_cue"] is not None]
        onsets = [r["since_onset"] for r in positive if r["since_onset"] is not None]
        peaks = [r["since_peak"] for r in positive]
        held = [t for t in dl_data.load_trials(FOLDER, window=window)
                if t["session"] == session and t["label"] != "negative"]
        probe = None
        if held:
            probe = infer_cost(model, [(float(t), v)
                                       for t, v in zip(held[0]["times"], held[0]["values"])])
        summary.update(positives=len(rows), fired=len(positive), missed=missed,
                       fire_rate=round(len(positive) / max(1, len(rows)), 3),
                       cue_median=None if not cues else round(statistics.median(cues), 3),
                       cue_p90=None if not cues else round(float(np.percentile(cues, 90)), 3),
                       onset_median=None if not onsets else round(statistics.median(onsets), 3),
                       onset_p90=None if not onsets else round(float(np.percentile(onsets, 90)), 3),
                       peak_median=None if not peaks else round(statistics.median(peaks), 3),
                       infer_ms=None if probe is None else round(probe, 3))
    if mode in ("negatives", "both"):
        events, fired, used, available = negatives(model, session, window, overrides, limit)
        summary.update(negative_trials=used, negative_available=available,
                       false_events=events, false_trials=fired)
    print(json.dumps(summary, ensure_ascii=False))
    if detail and rows:
        print(json.dumps(rows, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
