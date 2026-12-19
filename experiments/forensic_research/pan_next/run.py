"""PAN 2025 train-only adjacent-sentence detector."""

import argparse
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import precision_recall_curve
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from experiments.forensic_research.style.pan_pilot import AlignmentError, read_problem, vector


def partition(name):
    bucket = int(hashlib.sha256(f"pan-next-v1/{name}".encode()).hexdigest(), 16) % 10
    return ("fit", "development", "evaluation")[(bucket >= 6) + (bucket >= 8)]


def load(path):
    groups = {phase: [] for phase in ("fit", "development", "evaluation")}
    excluded = {"unaligned": 0, "short": 0}
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError("Duplicate archive member")
        for name in sorted(names):
            member = PurePosixPath(name)
            if "train" not in member.parts[:-1] or not re.fullmatch(
                r"problem-.+\.txt", member.name
            ):
                continue
            try:
                lines, cuts = read_problem(archive, member)
            except AlignmentError:
                excluded["unaligned"] += 1
                continue
            if len(lines) < 3:
                excluded["short"] += 1
                continue
            groups[partition(name)].append((member.parts[0], lines, cuts))
    return groups, excluded


def features(documents, vectorizers, fit=False):
    sentences = []
    left, right, labels, strata = [], [], [], []
    for subtask, lines, cuts in documents:
        offset = len(sentences)
        sentences.extend(lines)
        left.extend(range(offset, offset + len(lines) - 1))
        right.extend(range(offset + 1, offset + len(lines)))
        boundaries = set(cuts)
        labels.extend(i in boundaries for i in range(1, len(lines)))
        strata.extend([subtask] * (len(lines) - 1))
    style = np.array([[*vector(line), np.log1p(len(line))] for line in sentences])
    columns = [abs(style[left] - style[right])]
    for encoder in vectorizers:
        matrix = encoder.fit_transform(sentences) if fit else encoder.transform(sentences)
        similarity = np.asarray(matrix[left].multiply(matrix[right]).sum(axis=1))
        columns.append(similarity)
    return np.column_stack(columns), np.array(labels), np.array(strata)


def threshold(labels, scores):
    precision, recall, thresholds = precision_recall_curve(labels, scores)
    total = precision[:-1] + recall[:-1]
    f1 = np.divide(
        2 * precision[:-1] * recall[:-1], total, out=np.zeros_like(total), where=total > 0
    )
    return float(thresholds[np.flatnonzero(f1 == f1.max())[-1]])


def metrics(labels, predicted):
    p, n, tp = int(labels.sum()), len(labels), int((labels & predicted).sum())
    count = int(predicted.sum())
    return {
        "transitions": n,
        "truth_positive": p,
        "predicted_positive": count,
        "true_positive": tp,
        "f1": 2 * tp / (p + count) if p + count else None,
        "accuracy": float(np.mean(labels == predicted)),
    }


def run(path):
    groups, excluded = load(path)
    encoders = [
        TfidfVectorizer(ngram_range=(1, 2), min_df=3, max_features=25_000),
        TfidfVectorizer(
            analyzer="char", lowercase=False, ngram_range=(3, 5), min_df=3, max_features=25_000
        ),
    ]
    train_x, train_y, _ = features(groups["fit"], encoders, fit=True)
    model = make_pipeline(StandardScaler(), LogisticRegression(C=1, max_iter=500))
    model.fit(train_x, train_y)
    dev_x, dev_y, _ = features(groups["development"], encoders)
    cutoff = threshold(dev_y, model.decision_function(dev_x))
    eval_x, eval_y, strata = features(groups["evaluation"], encoders)
    predictions = model.decision_function(eval_x) >= cutoff
    summary = {}
    for key in ("pooled", *sorted(set(strata))):
        mask = np.ones_like(eval_y) if key == "pooled" else strata == key
        truth = eval_y[mask]
        summary[key] = {
            "model": metrics(truth, predictions[mask]),
            "all_boundary": metrics(truth, np.ones_like(truth)),
            "no_boundary": metrics(truth, np.zeros_like(truth)),
        }
    return {
        "archive_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "protocol_sha256": hashlib.sha256(
            Path(__file__).with_name("PROTOCOL.md").read_bytes()
        ).hexdigest(),
        "documents": {phase: len(rows) for phase, rows in groups.items()},
        "excluded": excluded,
        "cutoff": cutoff,
        "evaluation": summary,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    print(json.dumps(run(parser.parse_args().archive), indent=2))
