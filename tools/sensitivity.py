"""Event-level sensitivity: how often does the live recognizer fire on real movement?

Usage::

    PYTHONPATH=src python tools/sensitivity.py <model.npz|model.pt> \
        [sessions=s01,s02,s03] [neg_limit=15] [pos_limit=60] [interval=0.05] [label=name]

``latency.py`` measures the recognizer at the *exported* gate, which makes it hard to
answer the one question a false-activation complaint raises: what gate would actually
stop the spurious events, and what does that cost in recall?  This script records the
windows the recognizer would score (one per ``interval`` seconds, with the model's own
preprocessing), keeps the **ungated** softmax for every tick, and then replays the
recognizer's decision logic for a grid of ``(threshold, margin, debounce)`` triples.
Events, not windows, are counted: a false event is a spurious activation the user would
feel, and hit rate is measured against the cue of each positive trial.

A ``.npz`` model is replayed through the plugin's own ``NumpyModel``; a ``.pt`` is replayed
through the IMUDINO finetune path (same resample, same ``pad_batch``/standardize mode that
the training windows used), so the two are comparable.
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, os.environ.get("RINGO_FINETUNE_DIR", str(ROOT / "tmp" / "dl")))

import latency                                                # noqa: E402
from ring.apps.vpet import dl, dl_data                        # noqa: E402
from ring.apps.vpet.gestures import RATE, WINDOW, StreamRecognizer  # noqa: E402

FOLDER = ROOT / "data" / "vpet_full"
CACHE = ROOT / "tmp" / "dl" / "sens"
GRID = [(0.0, 0.0), (0.3, 0.0), (0.5, 0.1), (0.6, 0.2), (0.7, 0.2), (0.8, 0.3)]
DEBOUNCES = [0.05, 0.2, 0.4]


def no_window(labels):
    """A tick without a full window answers "negative" (``predict(None)``), so no gate
    may accept it: mark the probabilities below every threshold in the grid."""
    return np.full(len(labels), -1.0, dtype=np.float32)


class NumpyProbe:
    """``NumpyModel`` that records the ungated softmax instead of applying the gate."""
    labels = None

    def __init__(self, model):
        self.model = model
        self.labels = list(model.labels)
        self.window = float(getattr(model, "window", WINDOW))
        self.cooldown = float(getattr(model, "cooldown", .8))
        self.ticks = []
        self.seconds = 0.0
        self.total = 0.0
        self._tick = None

    def prepare(self, samples):
        self._tick = float(samples[-1][0]) if samples else None
        return self.model.prepare(samples)

    def predict(self, prepared):
        started = time.perf_counter()
        probs = no_window(self.labels) if prepared is None else self.model.forward(prepared)[0]
        elapsed = time.perf_counter() - started
        self.seconds += elapsed
        self.total += elapsed
        if self._tick is not None:
            self.ticks.append((self._tick, probs))
        return dl.NEGATIVE, 0.0


class TorchProbe:
    """The IMUDINO finetune path, tick by tick, with the ungated softmax recorded."""
    labels = None

    def __init__(self, path):
        import torch
        from imudino_finetune import build_model, forward_logits  # noqa: E402

        checkpoint = torch.load(path, map_location="cpu", weights_only=False)
        args = SimpleNamespace(backbone=checkpoint.get("backbone") or "imuformer_huge_patch16",
                               unfreeze=int(checkpoint.get("unfreeze") or 8),
                               head=checkpoint.get("head") or "linear", dropout=0.0)
        backbone, head, _, _ = build_model(args)
        backbone.load_state_dict(checkpoint["state"], strict=False)
        head.load_state_dict(checkpoint["head_state"])
        backbone.eval()
        head.eval()
        self.torch, self.backbone, self.head = torch, backbone, head
        self.labels = list(dl.LABELS)
        self.window = float(checkpoint.get("window", WINDOW))
        self.cooldown = float(checkpoint.get("cooldown", .8))
        self.rate = int(checkpoint.get("rate", RATE))
        self.length = int(checkpoint.get("length", 48))
        self.standardize = checkpoint.get("standardize", "none")
        self.detrend = bool(checkpoint.get("detrend", True))
        self.align = bool(checkpoint.get("align") or False)
        self.threshold = float(checkpoint.get("threshold", 0.0))
        self.margin = float(checkpoint.get("margin", 0.0))
        self.ticks = []
        self.seconds = 0.0
        self.total = 0.0
        self._tick = None

    def prepare(self, samples):
        if not samples or len(samples) < 12:
            return None
        times = np.asarray([s[0] for s in samples], dtype=float)
        values = np.asarray([s[1] for s in samples], dtype=float)
        if np.any(np.diff(times) <= 0) or times[-1] - times[0] < self.window * .7:
            return None
        raw = dl_data.resample(times, values, float(times[-1]),
                               int(round(self.rate * self.window)),
                               self.detrend, self.align, self.window)
        if raw is None:
            return None
        self._tick = float(times[-1])
        return raw[None].astype(np.float32)

    def predict(self, prepared):
        from imudino_finetune import forward_logits  # noqa: E402

        started = time.perf_counter()
        if prepared is None:
            probs = no_window(self.labels)
        else:
            with self.torch.inference_mode():
                logits = forward_logits(self.backbone, self.head, self.torch, prepared,
                                        self.length, self.standardize, "cpu", self.rate)
                probs = self.torch.softmax(logits, dim=1)[0].cpu().numpy()
        elapsed = time.perf_counter() - started
        self.seconds += elapsed
        self.total += elapsed
        if self._tick is not None:
            self.ticks.append((self._tick, probs))
        return dl.NEGATIVE, 0.0


def probe_for(path):
    if Path(path).suffix == ".pt":
        return TorchProbe(path)
    from ring.apps.vpet.gestures import Model
    return NumpyProbe(Model.load(path))


def record(probe, trial, roll, interval):
    probe.ticks = []
    recognizer = StreamRecognizer(probe, inference_interval=interval, debounce=.05)
    for item in latency.items_for(trial, roll):
        recognizer.push(item)
    return list(probe.ticks)


def replay(ticks, labels, *, threshold, margin, debounce, cooldown):
    """The recognizer's own event logic, replayed over recorded ticks."""
    events = []
    pending_label, pending_since, last_label = dl.NEGATIVE, None, dl.NEGATIVE
    last_event = -float("inf")
    for stamp, probs in ticks:
        top = int(np.argmax(probs))
        confidence = float(probs[top])
        runner_up = float(np.partition(probs, -2)[-2]) if len(probs) > 1 else 0.0
        label = labels[top] if (confidence >= threshold and confidence - runner_up >= margin) \
            else dl.NEGATIVE
        if label == dl.NEGATIVE or label not in labels:
            pending_label, last_label = dl.NEGATIVE, dl.NEGATIVE
            continue
        if label != pending_label:
            pending_label, pending_since = label, stamp
            continue
        if stamp - pending_since < debounce:
            continue
        if label == last_label or (label != "release" and stamp - last_event < cooldown):
            continue
        last_label, last_event = label, stamp
        events.append((stamp, label))
    return events


def confidence_stats(records):
    negative, positive = [], []
    for row in records:
        probs = np.stack([p for _, p in row["ticks"]])
        top = probs.argmax(axis=1)
        confidence = probs.max(axis=1)
        runner = np.partition(probs, -2, axis=1)[:, -2]
        row["top"] = top
        row["confidence"] = confidence
        row["runner"] = runner
        if row["label"] == dl.NEGATIVE:
            negative.append(probs)
        else:
            positive.append(probs)
    def percentiles(values):
        if not values:
            return None
        values = np.concatenate(values)
        return dict(p10=round(float(np.percentile(values, 10)), 3),
                    p50=round(float(np.percentile(values, 50)), 3),
                    p90=round(float(np.percentile(values, 90)), 3))
    summary = dict(negative_ticks=int(sum(len(p) for p in negative)),
                   positive_ticks=int(sum(len(p) for p in positive)))
    if negative:
        summary["negative_confidence"] = percentiles([p.max(axis=1) for p in negative])
        summary["negative_margin"] = percentiles([np.partition(p, -2, axis=1)[:, -2]
                                                  for p in negative])
        winners = np.concatenate([p.argmax(axis=1) for p in negative])
        counts = {dl.LABELS[i]: int((winners == i).sum()) for i in range(len(dl.LABELS))}
        summary["negative_argmax"] = counts
    if positive:
        summary["positive_confidence"] = percentiles([p.max(axis=1) for p in positive])
    return summary


def sweep(records, negative_minutes, sessions):
    rows = []
    for debounce in DEBOUNCES:
        for threshold, margin in GRID:
            hits, latencies, events, triggered, minutes = 0, [], 0, 0, 0.0
            for row in records:
                found = replay(row["ticks"], dl.LABELS, threshold=threshold, margin=margin,
                               debounce=debounce, cooldown=0.8)
                if row["label"] == dl.NEGATIVE:
                    minutes += row["duration"] / 60
                    events += len(found)
                    triggered += 1 if found else 0
                else:
                    cue = row["cue"]
                    start = cue if cue is not None else row["ticks"][0][0]
                    good = [s for s, name in found if name == row["label"] and s >= start]
                    if good:
                        hits += 1
                        if cue is not None:
                            latencies.append(good[0] - start)
            rows.append(dict(debounce=debounce, threshold=threshold, margin=margin,
                             hit_rate=round(hits / max(1, sum(r["label"] != dl.NEGATIVE
                                                              for r in records)), 3),
                             latency_median=None if not latencies else
                             round(statistics.median(latencies), 3),
                             false_events=events,
                             false_per_minute=round(events / max(minutes, 1e-6), 2),
                             triggered_recordings=triggered,
                             negative_minutes=round(minutes, 2)))
    return rows


def main():
    model_path = sys.argv[1]
    options = {"sessions": "s01,s02,s03", "neg_limit": "15", "pos_limit": "60",
               "interval": "0.05", "label": Path(model_path).stem}
    for extra in sys.argv[2:]:
        if "=" in extra:
            key, _, value = extra.partition("=")
            options[key] = value
    sessions = [s for s in options["sessions"].split(",") if s]
    interval, negative_limit = float(options["interval"]), int(options["neg_limit"])
    positive_limit = int(options["pos_limit"])
    label = options["label"]

    probe = probe_for(model_path)
    trials = dl_data.load_trials(FOLDER, window=probe.window)
    records = []
    for session in sessions:
        held = [t for t in trials if t["session"] == session]
        negatives = [t for t in held if t["label"] == dl.NEGATIVE]
        roll = latency.pre_roll(negatives, session, probe.window + .2)
        for trial in sorted(held, key=lambda t: t["path"])[:]:
            is_negative = trial["label"] == dl.NEGATIVE
            limit = negative_limit if is_negative else positive_limit
            if limit <= 0:
                continue
            if is_negative:
                if sum(r["label"] == dl.NEGATIVE and r["session"] == session
                       for r in records) >= limit:
                    continue
            else:
                if sum(r["label"] == trial["label"] and r["session"] == session
                       for r in records) >= limit:
                    continue
            ticks = record(probe, trial, [] if is_negative else roll, interval)
            records.append(dict(path=Path(trial["path"]).name, label=trial["label"],
                                session=session, cue=trial.get("cue_time"),
                                duration=float(trial["duration"]), ticks=ticks))
            print(f"[{label}] {session} {trial['label']:8s} {Path(trial['path']).name:28s} "
                  f"ticks {len(ticks):4d}  running {probe.seconds:.1f}s", file=sys.stderr,
                  flush=True)

    stats = confidence_stats(records)
    summary = dict(model=Path(model_path).name, sessions=sessions, interval=interval,
                   tick_seconds=round(probe.total, 1),
                   infer_ms=round(probe.total / max(1, sum(len(r["ticks"]) for r in records))
                                  * 1000, 2),
                   studios=stats)
    negative_minutes = sum(r["duration"] for r in records if r["label"] == dl.NEGATIVE) / 60
    summary["negative_minutes"] = round(negative_minutes, 2)
    summary["rows"] = sweep(records, negative_minutes, sessions)

    CACHE.mkdir(parents=True, exist_ok=True)
    out = CACHE / f"{label}.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("model", "tick_seconds", "infer_ms",
                                              "negative_minutes", "studios")},
                     ensure_ascii=False))
    for row in summary["rows"]:
        print(f"deb {row['debounce']:.2f} thr {row['threshold']:.1f} mar {row['margin']:.1f} | "
              f"hit {row['hit_rate']:.3f} latency {row['latency_median']} | "
              f"false events {row['false_events']} ({row['false_per_minute']}/min) "
              f"recordings {row['triggered_recordings']}")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
