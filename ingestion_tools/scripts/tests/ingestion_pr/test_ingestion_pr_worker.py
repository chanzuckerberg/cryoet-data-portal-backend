"""Tests for the ingestion-PR SQS worker loop: delete-on-success, keep-on-failure, shutdown."""

import importlib.util
import json
import sys
from pathlib import Path

_MODULE_PATH = Path(__file__).resolve().parents[2] / "ingestion_pr" / "worker.py"
_spec = importlib.util.spec_from_file_location("ingestion_pr_worker", _MODULE_PATH)
worker = importlib.util.module_from_spec(_spec)
sys.modules["ingestion_pr_worker"] = worker
_spec.loader.exec_module(worker)


class _FakeSQS:
    def __init__(self, batches, shutdown):
        self._batches = list(batches)
        self._shutdown = shutdown
        self.deleted = []

    def receive_message(self, **_kwargs):
        if self._batches:
            return {"Messages": self._batches.pop(0)}
        self._shutdown.requested = True
        return {"Messages": []}

    def delete_message(self, QueueUrl, ReceiptHandle):  # noqa: N803 (boto3 kwarg names)
        self.deleted.append(ReceiptHandle)


def _run(messages, process):
    shutdown = worker._Shutdown()
    sqs = _FakeSQS([messages], shutdown)
    worker.run(sqs=sqs, shutdown=shutdown, queue_url="q", process=process)
    return sqs


def test_deletes_message_on_success():
    seen = []
    sqs = _run([{"Body": "a-body", "ReceiptHandle": "r1"}], process=seen.append)
    assert sqs.deleted == ["r1"]
    assert seen == ["a-body"]  # the raw SQS Body is passed straight to process_message


def test_keeps_message_when_processing_raises():
    def boom(_body):
        raise RuntimeError("infra down")

    sqs = _run([{"Body": "{}", "ReceiptHandle": "r1"}], process=boom)
    assert sqs.deleted == []


def test_stops_before_processing_when_already_shutdown():
    shutdown = worker._Shutdown()
    shutdown.requested = True
    sqs = _FakeSQS([[{"Body": "{}", "ReceiptHandle": "r1"}]], shutdown)
    worker.run(sqs=sqs, shutdown=shutdown, queue_url="q", process=lambda *_a: None)
    assert sqs.deleted == []


def test_process_message_drops_bad_upload(monkeypatch):
    def raise_validation(*_args):
        raise worker.ValidationError("bad config")

    monkeypatch.setattr(worker, "_process", raise_validation)
    body = json.dumps(
        {
            "Records": [
                {
                    "eventName": "ObjectCreated:Put",
                    "s3": {"bucket": {"name": "b"}, "object": {"key": "CZII/1/1/ingest.ready"}},
                },
            ],
        },
    )
    sqs = _run([{"Body": body, "ReceiptHandle": "r1"}], process=worker.process_message)
    assert sqs.deleted == ["r1"]
