"""V1 judge calibration against human labels. Stdlib only, no API call.

    python evals/calibrate.py labels.csv [run.csv]

labels.csv: columns case_id, human, judge (pass | fail | unknown), 30-50 rows labelled by a person from a
run export (run_evals.py --export). run.csv: a run export; its verdict column gives the observed pass rate to
correct (default: the judge column of labels.csv). Rows with an unknown on either side are left out and counted.

Human pass is the positive class. Sensitivity = judge passes what humans pass; specificity = judge fails what
humans fail. Corrected pass rate (Rogan-Gladen): (observed + specificity - 1) / (sensitivity + specificity - 1),
clipped to [0, 1], with a 95% bootstrap interval resampling both the labels and the run.
"""
import csv
import random
import sys

KAPPA_FLOOR = 0.61  # [CONFIRM] docs/OPEN_ITEMS.md: the report's inference (MLflow), not a decided threshold
RESAMPLES = 2000


def _rows(path, *columns):
    with open(path, newline="", encoding="utf-8") as f:
        return [tuple(row[c].strip().lower() for c in columns) for row in csv.DictReader(f)]


def agreement(pairs):
    """(kappa, sensitivity, specificity) for (human, judge) pairs of 'pass'/'fail'. None where undefined."""
    n = len(pairs)
    tp = sum(1 for h, j in pairs if h == j == "pass")
    tn = sum(1 for h, j in pairs if h == j == "fail")
    human_pass = sum(1 for h, _ in pairs if h == "pass")
    judge_pass = sum(1 for _, j in pairs if j == "pass")
    observed = (tp + tn) / n
    chance = (human_pass * judge_pass + (n - human_pass) * (n - judge_pass)) / n ** 2
    kappa = (observed - chance) / (1 - chance) if chance < 1 else None
    sensitivity = tp / human_pass if human_pass else None
    specificity = tn / (n - human_pass) if n - human_pass else None
    return kappa, sensitivity, specificity


def corrected(observed, sensitivity, specificity):
    """Rogan-Gladen corrected pass rate, or None when the judge is no better than chance."""
    if sensitivity is None or specificity is None or sensitivity + specificity - 1 <= 0:
        return None
    return min(1.0, max(0.0, (observed + specificity - 1) / (sensitivity + specificity - 1)))


def bootstrap(pairs, verdicts, resamples=RESAMPLES, seed=0):
    """95% interval of the corrected pass rate, resampling the labelled pairs and the run's verdicts."""
    rng, values = random.Random(seed), []
    for _ in range(resamples):
        sample = [rng.choice(pairs) for _ in pairs]
        run = [rng.choice(verdicts) for _ in verdicts]
        _, sens, spec = agreement(sample)
        value = corrected(sum(v == "pass" for v in run) / len(run), sens, spec)
        if value is not None:
            values.append(value)
    if len(values) < resamples / 2:
        return None  # too many resamples where the judge was no better than chance
    values.sort()
    return values[int(0.025 * len(values))], values[int(0.975 * len(values)) - 1]


def calibrate(labels, verdicts):
    """labels: (human, judge) pairs; verdicts: the run's judge verdicts. Returns a report dict."""
    pairs = [(h, j) for h, j in labels if h in ("pass", "fail") and j in ("pass", "fail")]
    known = [v for v in verdicts if v in ("pass", "fail")]
    if not pairs or not known:
        raise ValueError("no labelled pass/fail pairs or no pass/fail verdicts to correct")
    kappa, sensitivity, specificity = agreement(pairs)
    observed = sum(v == "pass" for v in known) / len(known)
    return {"labelled": len(pairs), "labels_left_out": len(labels) - len(pairs), "kappa": kappa,
            "sensitivity": sensitivity, "specificity": specificity, "observed_pass_rate": observed,
            "run_unknown": len(verdicts) - len(known),
            "corrected_pass_rate": corrected(observed, sensitivity, specificity),
            "interval_95": bootstrap(pairs, known)}


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not args:
        sys.exit(__doc__)
    labels = _rows(args[0], "human", "judge")
    verdicts = [v for (v,) in _rows(args[1], "verdict")] if len(args) > 1 else [j for _, j in labels]
    report = calibrate(labels, verdicts)
    for key, value in report.items():
        print(f"{key}: {value:.3f}" if isinstance(value, float) else f"{key}: {value}")
    if not 30 <= report["labelled"] <= 50:
        print(f"Note: {report['labelled']} usable labels; V1 asks for 30-50.")
    if report["kappa"] is None or report["kappa"] < KAPPA_FLOOR:
        print(f"WARNING: kappa below {KAPPA_FLOOR}: revise the judge rubric before trusting its pass rates.")


if __name__ == "__main__":
    main()
