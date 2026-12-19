import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from experiments.forensic_research.pan_next.run import features, metrics, partition, threshold


def test_features_use_only_within_document_transitions_and_training_vocabulary():
    encoder = TfidfVectorizer()
    documents = [
        ("easy", ["blue boat", "blue dock"], (1,)),
        ("hard", ["green pier", "green path"], ()),
    ]
    matrix, labels, strata = features(documents, [encoder], fit=True)
    assert matrix.shape == (2, 7)
    assert labels.tolist() == [True, False]
    assert strata.tolist() == ["easy", "hard"]
    features([("easy", ["unseen bog", "unseen grass"], (1,))], [encoder])
    assert "unseen" not in encoder.vocabulary_


def test_controls_and_threshold():
    labels = np.array([True, False, True])
    assert threshold(labels, np.array([0.9, 0.1, 0.8])) == 0.8
    assert metrics(labels, np.ones_like(labels))["f1"] == 0.8
    assert metrics(labels, np.zeros_like(labels))["accuracy"] == 1 / 3
    assert partition("easy/train/problem-123.txt") == partition("easy/train/problem-123.txt")
