import unittest
import numpy as np

from ring.apps.vpet.dataset import predict_trial
from ring.apps.vpet.gestures import StreamRecognizer


class FakeModel:
    cooldown = .8

    def predict(self, vector):
        return str(vector), 1.0


class BagTests(unittest.TestCase):
    def test_trial_requires_adjacent_windows(self):
        model = FakeModel()
        self.assertEqual(predict_trial(model, {"candidates": ["wave", "negative", "wave"]})[0],
                         "negative")
        self.assertEqual(predict_trial(model, {"candidates": ["wave", "wave", "negative"]})[0],
                         "wave")

    def test_stream_requires_persistent_prediction(self):
        class ConstantModel:
            cooldown = .8

            def predict(self, vector):
                return ("wave", 1.0) if vector is not None else ("negative", 0.0)

        recognizer = StreamRecognizer(ConstantModel())
        events = []
        for i in range(55):
            event = recognizer.push(dict(type="imu", timestamp=i / 50,
                                         acc=[0, 0, 9.8], gyr=[0, 0, 0]))
            if event:
                events.append(event)
        self.assertEqual([event["label"] for event in events], ["wave"])
        self.assertGreaterEqual(events[0]["timestamp"], .85)


if __name__ == "__main__":
    unittest.main()
