import tempfile
import unittest
from pathlib import Path

import numpy as np
from sklearn.ensemble import ExtraTreesClassifier

from ring.apps.vpet.gestures import Model
from ring.apps.vpet.tree import TreeModel


class TreeModelTests(unittest.TestCase):
    def test_serialized_tree_loads_through_runtime_dispatch(self):
        estimator = ExtraTreesClassifier(n_estimators=5, random_state=0, n_jobs=-1)
        estimator.fit(np.array([[0, 0], [0, 1], [1, 0], [1, 1]]),
                      ["negative", "negative", "wave", "wave"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "model.joblib"
            TreeModel(estimator, .4, approved=False).save(path)
            model = Model.load(path)
            self.assertIsInstance(model, TreeModel)
            self.assertFalse(model.approved)
            self.assertEqual(model.estimator.n_jobs, 1)
            self.assertEqual(model.predict(np.array([1, 0]))[0], "wave")


if __name__ == "__main__":
    unittest.main()
