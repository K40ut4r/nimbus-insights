import copy
import json
import math
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from ml import export_edge
from ml.export_edge import CHECKS, c_float, probability, render
from ml.rain import LogisticModel

RESULTS = Path(__file__).parent.parent / "ml" / "results"


@pytest.fixture
def report():
    return json.loads((RESULTS / "rain.json").read_text(encoding="utf-8"))


def macros(header):
    return dict(re.findall(r"^#define (EDGE_MODEL_\w+) (.+)$", header, re.M))


def numbers(text):
    return [float(v.rstrip("f")) for v in text.strip("{}").split(", ")]


def test_probability_matches_the_firmware_example():
    """test_logistic_model_maths in nimbus-station: z = 3.7."""
    m = {"mean": [0, 50, 0, 0], "scale": [1, 10, 1, 1], "coef": [-1, 0.5, 0, 0], "intercept": 0.2}
    assert probability(m, -2, 80, 6) == pytest.approx(1 / (1 + math.exp(-3.7)))


def test_probability_matches_the_training_code(report):
    m = report["edge_model"]
    trained = LogisticModel(np.array(m["mean"]), np.array(m["scale"]), np.array(m["coef"]), m["intercept"])
    for tend, rh, hour in CHECKS:
        a = 2 * np.pi * hour / 24
        expected = trained.probability(np.array([[tend, rh, np.sin(a), np.cos(a)]]))[0]
        assert probability(m, tend, rh, hour) == pytest.approx(expected)


def test_header_has_every_macro_the_firmware_reads(report):
    m, model = macros(render(report, "1.2.3")), report["edge_model"]
    assert m["EDGE_MODEL_VERSION"] == '"1.2.3"' and m["EDGE_MODEL_TRAINED"] == "1"
    for macro, key in (("MEAN", "mean"), ("SCALE", "scale"), ("COEF", "coef")):
        assert numbers(m[f"EDGE_MODEL_{macro}"]) == pytest.approx(model[key], rel=1e-7)
    assert numbers(m["EDGE_MODEL_INTERCEPT"]) == pytest.approx([model["intercept"]])
    assert numbers(m["EDGE_MODEL_THRESHOLD"]) == pytest.approx([model["alert_threshold"]])
    assert len(m) == 7


@pytest.mark.parametrize(
    ("value", "text"), [(1, "1.0f"), (0.15, "0.15f"), (-2.0, "-2.0f"), (1e-10, "1e-10f"), (0, "0.0f")]
)
def test_c_float_is_always_a_valid_literal(value, text):
    assert c_float(value) == text


@pytest.mark.parametrize(
    "change",
    [
        {"features": ["rh", "tend3h", "hour_sin", "hour_cos"]},
        {"coef": [1.0, 2.0, 3.0]},
        {"intercept": math.nan},
        {"scale": [1.0, 0.0, 1.0, 1.0]},
        {"alert_threshold": 1.0},
        {"alert_threshold": 0.08},
    ],
    ids=["order", "length", "nan", "zero-scale", "threshold", "latch-stuck"],
)
def test_broken_models_are_refused(report, change):
    bad = copy.deepcopy(report)
    bad["edge_model"].update(change)
    with pytest.raises(ValueError):
        render(bad, "1.0.0")


@pytest.mark.parametrize("version", ["1.0", "v1.0.0", "1.0.0\n"])
def test_version_must_be_semver(report, version):
    with pytest.raises(ValueError, match="version"):
        render(report, version)


def test_committed_header_is_up_to_date(report):
    header = (RESULTS / "edge_model.h").read_text(encoding="utf-8")
    version = macros(header)["EDGE_MODEL_VERSION"].strip('"')
    assert header == render(report, version), "run python -m ml.export_edge with a new version"


def test_command_without_a_report_explains(tmp_path, capsys):
    args = ["--version", "1.0.0", "--report", str(tmp_path / "none.json"), "--out", str(tmp_path / "x.h")]
    assert export_edge.main(args) == 1
    assert "python -m ml.rain" in capsys.readouterr().err


C_PROGRAM = """
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include "edge_model.h"
/* Same 32-bit float maths as nimbus::edgeFeatures and nimbus::predictRain */
int main(int argc, char** argv) {
  const float mean[4] = EDGE_MODEL_MEAN, scale[4] = EDGE_MODEL_SCALE, coef[4] = EDGE_MODEL_COEF;
  const float a = 2.0f * 3.14159265f * (float)atof(argv[3]) / 24.0f;
  const float x[4] = {(float)atof(argv[1]), (float)atof(argv[2]), sinf(a), cosf(a)};
  float z = EDGE_MODEL_INTERCEPT;
  for (int i = 0; i < 4; ++i) z += coef[i] * (x[i] - mean[i]) / scale[i];
  printf("%.8f %s %d", 1.0f / (1.0f + expf(-z)), EDGE_MODEL_VERSION, EDGE_MODEL_TRAINED);
  return 0;
}
"""


@pytest.mark.skipif(shutil.which("gcc") is None, reason="needs gcc (always there in CI)")
def test_header_compiles_and_gives_the_same_probabilities(report, tmp_path):
    (tmp_path / "edge_model.h").write_text(render(report, "1.0.0"), encoding="utf-8")
    (tmp_path / "main.c").write_text(C_PROGRAM, encoding="utf-8")
    exe = tmp_path / "main"
    subprocess.run(["gcc", "-Wall", "-Werror", str(tmp_path / "main.c"), "-o", str(exe), "-lm"], check=True)
    for inputs in CHECKS:
        run = subprocess.run([str(exe), *map(str, inputs)], check=True, capture_output=True, text=True)
        p, version, trained = run.stdout.split()
        assert float(p) == pytest.approx(probability(report["edge_model"], *inputs), abs=1e-5)
        assert (version, trained) == ("1.0.0", "1")
