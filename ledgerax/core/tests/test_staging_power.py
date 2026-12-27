"""Tests for the staging power function's CloudFront route (infra, staging only)."""

import importlib.util
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

HANDLER = Path(__file__).parents[3] / "infra/ledgerax_infra/staging_power/handler.py"
START = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)


class NotFoundError(Exception):
    """Stands in for the AWS "not found" errors."""


class FakeSsm:
    """Parameter Store kept in a dict."""

    exceptions = SimpleNamespace(ParameterNotFound=NotFoundError)

    def __init__(self):
        """Start empty."""
        self.values = {}

    def get_parameter(self, Name):  # noqa: N803 (AWS argument names)
        """Return a parameter or raise like AWS."""
        if Name not in self.values:
            raise NotFoundError
        return {"Parameter": {"Value": self.values[Name]}}

    def put_parameter(self, Name, Value, Type, Overwrite):  # noqa: N803
        """Store a parameter."""
        self.values[Name] = Value


class FakeKvs:
    """KeyValueStore that records each (billed) API call."""

    exceptions = SimpleNamespace(ResourceNotFoundException=NotFoundError)

    def __init__(self):
        """Start empty."""
        self.host = None
        self.calls = []

    def get_key(self, KvsARN, Key):  # noqa: N803
        """Return the route or raise like AWS."""
        self.calls.append("get")
        if self.host is None:
            raise NotFoundError
        return {"Value": self.host}

    def describe_key_value_store(self, KvsARN):  # noqa: N803
        """Return the ETag."""
        self.calls.append("describe")
        return {"ETag": "e"}

    def put_key(self, KvsARN, Key, Value, IfMatch):  # noqa: N803
        """Write the route."""
        self.calls.append("put")
        self.host = Value

    def delete_key(self, KvsARN, Key, IfMatch):  # noqa: N803
        """Remove the route."""
        self.calls.append("delete")
        self.host = None


@pytest.fixture
def power(monkeypatch):
    """Load the handler with fake AWS clients and a clock the test moves."""
    monkeypatch.setitem(sys.modules, "boto3", ModuleType("boto3"))
    spec = importlib.util.spec_from_file_location("staging_power_handler", HANDLER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ssm, kvs = FakeSsm(), FakeKvs()
    module._clients.update({"ssm": ssm, "cloudfront-keyvaluestore": kvs})
    clock = SimpleNamespace(now=START)
    monkeypatch.setattr(module, "_now", lambda: clock.now)
    monkeypatch.setenv("KVS_ARN", "arn:store-1")
    monkeypatch.setenv("ROUTE_PARAM", "/route")

    def run(host, after=timedelta(minutes=5)):
        """Move the clock, publish, and return the billed calls it took."""
        clock.now += after
        kvs.calls.clear()
        module.publish_route(host)
        return list(kvs.calls)

    return SimpleNamespace(run=run, kvs=kvs, ssm=ssm)


@pytest.mark.parametrize("host", ["task-a", None])
def test_unchanged_route_costs_one_call_a_day(power, host):
    """A day of 5-minute checks, awake or asleep, asks the store once."""
    power.run(host)
    power.run(host)  # confirms the first write
    calls = [c for _ in range(288) for c in power.run(host)]
    assert calls == ["get"]


def test_route_follows_wake_deploy_and_sleep(power):
    """Each change is written at once and confirmed by a later check."""
    for host in ("task-a", "task-b", None):
        assert power.run(host)[-1] in ("put", "delete")
        assert power.kvs.host == host
        assert power.run(host, timedelta(seconds=5)) == []  # not settled yet
        assert power.run(host) == ["get"]
        assert power.run(host) == []


def test_lost_race_is_repaired_by_the_next_check(power):
    """If a parallel run overwrote the store, the confirming check puts it back."""
    power.run("task-a")
    power.kvs.host = None
    power.run("task-a")
    assert power.kvs.host == "task-a"


def test_failed_write_is_retried(power, monkeypatch):
    """A route is remembered only after the store accepted it."""

    def fail(**_kwargs):
        """Fail like an AWS outage."""
        raise RuntimeError

    with monkeypatch.context() as patch:
        patch.setattr(power.kvs, "put_key", fail)
        with pytest.raises(RuntimeError):
            power.run("task-a")
    power.run("task-a")
    assert power.kvs.host == "task-a"


def test_replaced_store_is_filled_again(power, monkeypatch):
    """A new KeyValueStore does not inherit what was remembered of the old one."""
    power.run("task-a")
    power.run("task-a")
    power.kvs.host = None
    monkeypatch.setenv("KVS_ARN", "arn:store-2")
    power.run("task-a")
    assert power.kvs.host == "task-a"


def test_no_domain_makes_no_calls(power, monkeypatch):
    """Without a staging domain nothing is read or written."""
    monkeypatch.delenv("KVS_ARN")
    assert power.run("task-a") == []
    assert power.ssm.values == {}
