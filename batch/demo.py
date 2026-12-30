"""Depuis la racine : python -m batch.demo [--verify]."""

import argparse
import csv
import hashlib
import io
import json
import subprocess
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import boto3
import pandas as pd
import requests
import yaml
from botocore.config import Config

from src.dataset_config import load_config

K = ["kubectl", "--context", "kind-mlops-lab"]
REPORT = Path("reports/m10/batch-scoring")


def kubectl(*args, data=None):
    return subprocess.run(
        [*K, "-n", "mlflow", *args],
        input=data,
        text=True,
        stdout=subprocess.PIPE,
        check=True,
        timeout=20,
    ).stdout


@contextmanager
def forward(ns, resource, port):
    with subprocess.Popen(
        [*K, "-n", ns, "port-forward", resource, f":{port}", "--address=127.0.0.1"],
        stdout=subprocess.PIPE,
        text=True,
    ) as proc:
        try:
            import select

            if not select.select([proc.stdout], [], [], 15)[0]:
                raise TimeoutError(resource)
            line = proc.stdout.readline()
            if " -> " not in line:
                raise RuntimeError(f"Port-forward indisponible : {resource}")
            yield "http://" + line.split()[2]
        finally:
            proc.terminate()


def wait(name):
    deadline = time.monotonic() + 335
    while time.monotonic() < deadline:
        status = json.loads(kubectl("get", "job", name, "-ojson"))["status"]
        if status.get("succeeded"):
            logs = kubectl("logs", "job/" + name)
            return json.loads(logs.strip().splitlines()[-1])
        if status.get("failed"):
            raise RuntimeError(f"Job échoué : {name}")
        time.sleep(2)
    raise TimeoutError(name)


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(s3, frame, label):
    name = "scoring-batch-" + uuid.uuid4().hex[:12]
    job = yaml.safe_load(Path("batch/job.yaml").read_text())
    spec = job["spec"]["template"]["spec"]
    job["metadata"]["name"] = name
    spec["volumes"][0]["configMap"]["name"] = name
    env = {e["name"]: e for e in spec["containers"][0]["env"]}
    bucket = env["BUCKET"]["value"]
    prefix = f"{env['PREFIX']['value']}/{name}/{label}"
    env["PREFIX"]["value"] = prefix
    payload = frame.to_csv(index=False).encode()
    s3.put_object(Bucket=bucket, Key=prefix + "/input.csv", Body=payload)
    files = [
        "src/__init__.py",
        "src/dataset_config.py",
        "src/scoring_batch.py",
        "dataset.yaml",
        "gx/expectations/scoring_contract.json",
    ]
    kubectl("create", "configmap", name, *["--from-file=" + f for f in files])
    try:
        kubectl("create", "-f", "-", data=json.dumps(job))
        stats = wait(name)
    except Exception:
        print(kubectl("get", "pods", "-l", "job-name=" + name))
        print(kubectl("logs", "job/" + name, "--tail=8"))
        raise
    finally:
        kubectl("delete", "configmap", name, "--wait=false")

    def read(key):
        return list(
            csv.DictReader(
                io.StringIO(
                    s3.get_object(Bucket=bucket, Key=f"{prefix}/{key}.csv")["Body"].read().decode()
                )
            )
        )

    good, bad = read("results"), read("rejects")
    check(
        len(frame) == stats["rows"]
        and len(good) == stats["accepted"]
        and len(bad) == stats["rejected"],
        "Comptage incohérent",
    )
    check(
        sorted(int(r["row_id"]) for r in good + bad) == list(range(1, len(frame) + 1)),
        "Identifiants incohérents",
    )
    check(
        all(r["model_version"] == stats["model_version"] and r.pop("timestamp") for r in good),
        "Version ou date absente",
    )
    stats.update(
        job=name,
        bucket=bucket,
        input_sha256=hashlib.sha256(payload).hexdigest(),
        business_sha256=hashlib.sha256(json.dumps([good, bad]).encode()).hexdigest(),
        results=good[:2],
        rejects=bad[:2],
    )
    print(json.dumps(stats), flush=True)
    REPORT.mkdir(parents=True, exist_ok=True)
    (REPORT / f"{name}.json").write_text(json.dumps(stats, indent=2) + "\n")
    return stats, good


def compare(frame, stats, good):
    pod = subprocess.check_output(
        [
            *K,
            "-n",
            "scoring",
            "get",
            "pods",
            "-l",
            "serving.knative.dev/service=scoring-model-predictor",
            "-ojsonpath={.items[0].metadata.name}",
        ],
        text=True,
        timeout=15,
    )
    with forward("scoring", "pod/" + pod, 8000) as url:
        version = requests.get(url + "/version", timeout=10).json()["model_version"]
        check(version == stats["model_version"], f"API v{version}, batch v{stats['model_version']}")
        sample = good[:20]
        rows = frame.iloc[[int(r["row_id"]) - 1 for r in sample]]
        response = requests.post(
            url + "/predict", json={"instances": rows.to_dict("records")}, timeout=20
        )
        response.raise_for_status()
        data = response.json()
    check(
        data["model_version"] == version and data["threshold"] == stats["threshold"],
        "Version ou seuil différent",
    )
    errors = []
    for r, p in zip(sample, data["predictions"], strict=True):
        check(int(r["decision"]) == p["prediction"], "Décision différente")
        errors.append(abs(float(r["probability"]) - p["probability"]))
    check(max(errors) < 1e-4, "Probabilités divergentes")
    return dict(
        api_threshold=data["threshold"],
        api_version_model=version,
        identical_decisions=len(errors),
        max_absolute_error=max(errors),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    cfg = load_config()
    frame = pd.read_csv("data/processed/test.csv")[cfg.features]
    frame.loc[len(frame) - 1, cfg.numeric[0]] = -1
    with forward("storage", "svc/s3", 8333) as endpoint:
        s3 = boto3.client(
            "s3",
            endpoint_url=endpoint,
            config=Config(connect_timeout=5, read_timeout=20, retries={"max_attempts": 2}),
        )
        first, good = run(s3, frame, "demo")
        if args.verify:
            api = compare(frame, first, good)
            second, _ = run(s3, frame, "replay")
            check(
                first["business_sha256"] == second["business_sha256"]
                and first["threshold"] == second["threshold"],
                "Rejeu divergent",
            )
            bench, _ = run(
                s3,
                frame.sample(n=100 * len(frame), replace=True, random_state=42),
                "synthetic-x100",
            )
            summary = dict(**api, replay=True, jobs=[j["job"] for j in (first, second, bench)])
            print(summary)
            (REPORT / (first["job"] + "-checks.json")).write_text(
                json.dumps(summary, indent=2) + "\n"
            )


if __name__ == "__main__":
    main()
