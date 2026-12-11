import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from ring.apps.vpet import dataset


class CollectionTests(unittest.TestCase):
    def test_collect_marks_cue_and_complete_trial(self):
        frames = [dict(type="imu", timestamp=i * .01, acc=[0, 0, 9.8],
                       gyr=[0, 0, 0]) for i in range(200)]
        ticks = iter(i * .01 for i in range(300))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trial.jsonl"
            with patch.object(dataset, "ringo_messages", return_value=iter(frames)), \
                    patch.object(dataset.time, "monotonic", side_effect=lambda: next(ticks)):
                count = dataset.collect(path, label="wave", session="s04", ring="ring",
                                        wearing="right_index_up", duration=1, prepare=.03)
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertGreaterEqual(count, 12)
            self.assertEqual(rows[1]["type"], "cue")
            self.assertTrue(rows[-1]["complete"])

    def test_partial_test_session_cannot_approve_model(self):
        trials = [dict(session=session, label=label, vectors=[np.array([float(i), 0])],
                       candidates=[np.array([float(i), 0])], duration=1, median_dt=.005,
                       path=session + label)
                  for session in ("s01", "s02")
                  for i, label in enumerate(dataset.LABELS)]
        trials.append(dict(session="s04", label="wave", vectors=[np.array([0., 0.])],
                           candidates=[np.array([0., 0.])], duration=1, median_dt=.005,
                           path="s04wave"))
        with tempfile.TemporaryDirectory() as tmp, patch.object(dataset, "load_trials", return_value=trials):
            report = dataset.train("unused", Path(tmp) / "model.json",
                                   Path(tmp) / "report.json", test_session="s04")
        self.assertEqual(report["test_labels"], ["wave"])
        self.assertFalse(report["approved"])


if __name__ == "__main__":
    unittest.main()
