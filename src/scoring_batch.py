"""Scoring S3 par morceaux, contrat GX du Lab 3."""

import csv
import io
import json
import os
import time
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory

import boto3
import mlflow.sklearn
import pandas as pd
from mlflow import MlflowClient

from src.dataset_config import load_config


def champion(client):
    name = "scoring-model"
    resolved = client.get_model_version_by_alias(name, "champion")
    version = str(resolved.version)
    path = mlflow.artifacts.download_artifacts(artifact_uri=f"models:/{name}/{version}")
    threshold = float(client.get_run(resolved.run_id).data.params["decision_threshold"])
    if not 0 <= threshold <= 1:
        raise ValueError("Seuil hors domaine")
    return mlflow.sklearn.load_model(path), version, threshold


def domains(cfg, path):
    rules = {}
    for expectation in json.loads(Path(path).read_text())["expectations"]:
        args = expectation["kwargs"]
        col = args.get("column")
        if col in cfg.features and expectation["type"] in (
            "expect_column_values_to_be_between",
            "expect_column_values_to_be_in_set",
        ):
            rules[col] = args
    for col in cfg.features:
        keys = {"min_value", "max_value"} if col in cfg.numeric else {"value_set"}
        if not keys.issubset(rules.get(col, {})):
            raise ValueError(f"Contrat Lab 3 incomplet : {col}")
    return rules


def score(stream, outputs, cfg, rules, snapshot, size):
    if size < 1:
        raise ValueError("CHUNK_SIZE doit être positif")
    model, version, threshold = snapshot
    reader = csv.reader(stream, strict=True)
    header = next(reader, [])
    if len(header) != len(set(header)) or not set(cfg.features).issubset(header):
        raise ValueError("En-tête incomplet ou dupliqué")
    good, bad = map(csv.writer, outputs)
    good.writerow(["row_id", "probability", "decision", "model_version", "timestamp"])
    bad.writerow(["row_id", "reason"])
    total = accepted = rejected = 0
    while rows := list(islice(reader, size)):
        records = {}
        for i, row in enumerate(rows, total + 1):
            if len(row) != len(header):
                bad.writerow([i, "largeur CSV"])
                rejected += 1
            else:
                records[i] = dict(zip(header, row, strict=True))
        total += len(rows)
        if not records:
            continue
        frame = pd.DataFrame.from_dict(records, orient="index")[cfg.features]
        reasons = pd.Series("", index=frame.index)
        for col in cfg.features:
            rule = rules[col]
            values = frame[col]
            if col in cfg.numeric:
                frame[col] = pd.to_numeric(values, errors="coerce").astype(float)
                valid = frame[col].between(rule["min_value"], rule["max_value"])
            else:
                valid = values.isin(rule["value_set"])
            reasons[~valid & (reasons == "")] = f"{col}: type ou domaine"
            reasons[values.str.strip() == ""] = f"{col}: manquant"
        errors = reasons[reasons != ""]
        bad.writerows(errors.items())
        rejected += len(errors)
        valid_rows = frame.loc[reasons == ""]
        if not valid_rows.empty:
            probabilities = model.predict_proba(valid_rows)[:, 1]
            stamp = datetime.now(UTC).isoformat()
            for idx, p in zip(valid_rows.index, probabilities, strict=True):
                if not 0 <= p <= 1:
                    raise ValueError("Probabilité invalide")
                good.writerow([idx, float(p), int(p >= threshold), version, stamp])
                accepted += 1
    if accepted + rejected != total:
        raise RuntimeError("Réconciliation impossible")
    return dict(
        rows=total, accepted=accepted, rejected=rejected, model_version=version, threshold=threshold
    )


def main():
    start = time.monotonic()
    bucket, prefix = os.environ["BUCKET"], os.environ["PREFIX"]
    size = int(os.environ["CHUNK_SIZE"])
    cfg = load_config()
    rules = domains(cfg, "scoring_contract.json")
    snapshot = champion(MlflowClient())
    s3 = boto3.client("s3")
    body = s3.get_object(Bucket=bucket, Key=f"{prefix}/input.csv")["Body"]
    with TemporaryDirectory() as tmp:
        results, rejects = [Path(tmp) / name for name in ("results.csv", "rejects.csv")]
        with (
            io.TextIOWrapper(body, encoding="utf-8-sig", newline="") as stream,
            results.open("w", newline="") as good,
            rejects.open("w", newline="") as bad,
        ):
            stats = score(stream, (good, bad), cfg, rules, snapshot, size)
        for file in (results, rejects):
            s3.upload_file(str(file), bucket, f"{prefix}/{file.name}")
    elapsed = time.monotonic() - start
    print(
        json.dumps(
            dict(
                **stats,
                prefix=prefix,
                chunk_size=size,
                seconds=elapsed,
                rows_per_second=stats["rows"] / elapsed,
            )
        )
    )


if __name__ == "__main__":
    main()
