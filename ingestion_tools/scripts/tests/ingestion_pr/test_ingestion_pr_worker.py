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
    assert seen == ["a-body"]


def test_keeps_message_when_processing_raises():
    def boom(_body):
        raise RuntimeError("infra down")

    sqs = _run([{"Body": "{}", "ReceiptHandle": "r1"}], process=boom)
    assert sqs.deleted == []


def test_keeps_polling_when_delete_fails():
    shutdown = worker._Shutdown()
    seen = []

    class _FailingDeleteSQS(_FakeSQS):
        def delete_message(self, QueueUrl, ReceiptHandle):  # noqa: N803 (boto3 kwarg names)
            raise RuntimeError("delete failed")

    sqs = _FailingDeleteSQS(
        [[{"Body": "a", "ReceiptHandle": "r1"}], [{"Body": "b", "ReceiptHandle": "r2"}]],
        shutdown,
    )
    worker.run(sqs=sqs, shutdown=shutdown, queue_url="q", process=seen.append)
    assert seen == ["a", "b"]


def test_eventually_deletes_after_a_transient_delete_failure():
    shutdown = worker._Shutdown()
    seen = []

    class _FlakyDeleteSQS(_FakeSQS):
        def __init__(self, batches, shutdown):
            super().__init__(batches, shutdown)
            self._delete_calls = 0

        def delete_message(self, QueueUrl, ReceiptHandle):  # noqa: N803 (boto3 kwarg names)
            self._delete_calls += 1
            if self._delete_calls == 1:
                raise RuntimeError("transient delete failure")
            super().delete_message(QueueUrl=QueueUrl, ReceiptHandle=ReceiptHandle)

    # Same message redelivered after the first delete fails; the retry delete must succeed.
    sqs = _FlakyDeleteSQS(
        [[{"Body": "a", "ReceiptHandle": "r1"}], [{"Body": "a", "ReceiptHandle": "r1"}]],
        shutdown,
    )
    worker.run(sqs=sqs, shutdown=shutdown, queue_url="q", process=seen.append)
    assert seen == ["a", "a"]  # processed on first delivery and on redelivery
    assert sqs.deleted == ["r1"]  # the second (successful) delete removed it


def test_keeps_polling_when_receive_fails():
    shutdown = worker._Shutdown()
    seen = []

    class _FlakyReceiveSQS(_FakeSQS):
        def __init__(self, batches, shutdown):
            super().__init__(batches, shutdown)
            self._receive_calls = 0

        def receive_message(self, **kwargs):
            self._receive_calls += 1
            if self._receive_calls == 1:
                raise RuntimeError("transient receive failure")
            return super().receive_message(**kwargs)

    # First receive raises; the loop must survive and process the message on the retry.
    sqs = _FlakyReceiveSQS([[{"Body": "a", "ReceiptHandle": "r1"}]], shutdown)
    worker.run(sqs=sqs, shutdown=shutdown, queue_url="q", process=seen.append)
    assert seen == ["a"]
    assert sqs.deleted == ["r1"]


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
