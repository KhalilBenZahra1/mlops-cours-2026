import csv
import io
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from src import scoring_batch as batch

CFG = batch.load_config()
RULES = batch.domains(CFG, "gx/expectations/scoring_contract.json")
ROW = {
    c: RULES[c]["min_value"] if c in CFG.numeric else RULES[c]["value_set"][0] for c in CFG.features
}


def execute(rows, size=2, header=None):
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(header or CFG.features)
    writer.writerows(rows)
    stream.seek(0)
    outputs = [io.StringIO(), io.StringIO()]
    chunks = []

    def predict(frame):
        chunks.append(len(frame))
        return np.tile([0.6, 0.4], (len(frame), 1))

    stats = batch.score(
        stream, outputs, CFG, RULES, (SimpleNamespace(predict_proba=predict), "7", 0.4), size
    )
    good, bad = [list(csv.DictReader(io.StringIO(f.getvalue()))) for f in outputs]
    for row in good:
        assert row.pop("timestamp")
    return stats, good, bad, chunks


def test_chunks_and_replay():
    rows = [list(ROW.values())] * 5
    stats, good, bad, chunks = execute(rows)
    assert chunks == [2, 2, 1]
    assert stats["rows"] == stats["accepted"] == 5
    assert not bad
    assert all(r["decision"] == "1" and r["model_version"] == "7" for r in good)
    assert execute(rows, 3)[:3] == (stats, good, bad)


def test_reconciliation():
    rows = [list(ROW.values()), [], ["x"]]
    for col, value in [
        (CFG.numeric[0], -1),
        (CFG.numeric[0], "oops"),
        (CFG.categorical[0], "unknown-invalid"),
        (CFG.categorical[0], ""),
    ]:
        rows.append(list((ROW | {col: value}).values()))
    stats, good, bad, _ = execute(rows)
    assert stats["rows"] == stats["accepted"] + stats["rejected"] == len(rows)
    assert len(good) == 1
    assert [int(r["row_id"]) for r in good + bad] == list(range(1, len(rows) + 1))
    assert all(r["reason"] for r in bad)


def test_configuration(tmp_path):
    with pytest.raises(ValueError, match="CHUNK_SIZE"):
        execute([], 0)
    with pytest.raises(ValueError, match="En-tête"):
        execute([], header=CFG.features[:-1])
    path = tmp_path / "suite.json"
    path.write_text('{"expectations":[]}')
    with pytest.raises(ValueError, match="incomplet"):
        batch.domains(CFG, path)


@pytest.mark.parametrize("threshold", ["0.27", "nan", "1.1"])
def test_pinned(monkeypatch, threshold):
    client = Mock()
    client.get_model_version_by_alias.return_value = SimpleNamespace(version="8", run_id="run8")
    client.get_run.return_value.data.params = {"decision_threshold": threshold}
    download = Mock(return_value="snapshot")
    monkeypatch.setattr(batch.mlflow.artifacts, "download_artifacts", download)
    monkeypatch.setattr(batch.mlflow.sklearn, "load_model", Mock(return_value="model8"))
    if threshold == "0.27":
        assert batch.champion(client) == ("model8", "8", 0.27)
    else:
        with pytest.raises(ValueError, match="Seuil"):
            batch.champion(client)
    client.get_model_version_by_alias.assert_called_once_with("scoring-model", "champion")
    client.get_run.assert_called_once_with("run8")
    download.assert_called_once_with(artifact_uri="models:/scoring-model/8")
