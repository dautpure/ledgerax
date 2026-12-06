"""Put staging to sleep when nobody uses it, and wake it on request.

STAGING ONLY, NEVER FOR PRODUCTION. ``config.load`` refuses ``sleep_when_idle``
for ``prod``. See ``docs/operations/staging-sleep.md``.

Staging has no load balancer. Asleep means the ECS service runs 0 tasks and
the RDS instance is stopped. The "staging link" (this function's URL, which
never changes) shows a Wake button while asleep, and redirects to the running
task's public address while awake. The wanted state is kept in an SSM
parameter; :func:`reconcile` moves the real resources towards it and is safe to
call any number of times.

Entry points:

* :func:`handler` for the function URL and the EventBridge schedules
  (``{"action": "check"}`` every 5 minutes, ``{"action": "sleep"}`` at night);
* :func:`on_event` and :func:`is_complete` for the deploy-time custom
  resource that wakes staging before a new version rolls out.
"""

from __future__ import annotations

import contextlib
import html
import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3

AWAKE = "awake"
ASLEEP = "asleep"

_clients: dict[str, Any] = {}


def _client(name: str) -> Any:
    """Return a cached boto3 client.

    Args:
        name: AWS service name, e.g. ``rds``.

    Returns:
        The client.
    """
    if name not in _clients:
        _clients[name] = boto3.client(name)
    return _clients[name]


def _now() -> datetime:
    """Return the current time in UTC.

    Returns:
        A timezone-aware datetime.
    """
    return datetime.now(UTC)


# --------------------------------------------------------------------------- state


def get_state() -> dict[str, str]:
    """Read the wanted state from SSM.

    Returns:
        ``{"state": "awake" | "asleep", "since": ISO time, "by": who}``.
        A missing parameter counts as awake since now (first run).
    """
    try:
        raw = _client("ssm").get_parameter(Name=os.environ["STATE_PARAM"])["Parameter"]["Value"]
        return dict(json.loads(raw))
    except _client("ssm").exceptions.ParameterNotFound:
        return set_state(AWAKE, "first run")


def set_state(state: str, by: str) -> dict[str, str]:
    """Store the wanted state in SSM.

    Args:
        state: ``awake`` or ``asleep``.
        by: Who or what asked, shown on the status page.

    Returns:
        The stored state.
    """
    value = {"state": state, "since": _now().isoformat(timespec="seconds"), "by": by}
    _client("ssm").put_parameter(
        Name=os.environ["STATE_PARAM"], Value=json.dumps(value), Type="String", Overwrite=True
    )
    return value


# ----------------------------------------------------------------------- resources


def db_status() -> str:
    """Return the RDS instance status, e.g. ``available`` or ``stopped``.

    Returns:
        The status string.
    """
    rds = _client("rds")
    db = rds.describe_db_instances(DBInstanceIdentifier=os.environ["DB_INSTANCE"])
    return str(db["DBInstances"][0]["DBInstanceStatus"])


def start_db() -> None:
    """Start the RDS instance; ignore it if it is not in a startable state."""
    rds = _client("rds")
    with contextlib.suppress(rds.exceptions.InvalidDBInstanceStateFault):
        rds.start_db_instance(DBInstanceIdentifier=os.environ["DB_INSTANCE"])


def stop_db() -> None:
    """Stop the RDS instance; ignore it if it is not in a stoppable state."""
    rds = _client("rds")
    with contextlib.suppress(rds.exceptions.InvalidDBInstanceStateFault):
        rds.stop_db_instance(DBInstanceIdentifier=os.environ["DB_INSTANCE"])


def service_name() -> str:
    """Find the web service (the only service in the staging cluster).

    Looked up instead of passed in: the service's task definition holds this
    function's URL, so passing the name would be a dependency cycle.

    Returns:
        The service ARN (ECS accepts it wherever a name is expected).
    """
    arns = _client("ecs").list_services(cluster=os.environ["CLUSTER"])["serviceArns"]
    # While a deploy replaces the service, two may exist briefly; prefer the web one.
    web = [a for a in arns if "WebService" in a]
    return str((web or arns)[0])


def desired_count() -> int:
    """Return the ECS service's desired task count.

    Returns:
        The count.
    """
    svc = _client("ecs").describe_services(cluster=os.environ["CLUSTER"], services=[service_name()])
    return int(svc["services"][0]["desiredCount"])


def set_desired_count(count: int) -> None:
    """Scale the ECS service.

    Args:
        count: Number of web tasks.
    """
    _client("ecs").update_service(
        cluster=os.environ["CLUSTER"], service=service_name(), desiredCount=count
    )


def serving_host() -> str | None:
    """Return the public DNS name of a healthy, running web task.

    There is no load balancer on staging, so each task gets its own public
    address. The newest healthy task wins (during a deploy two may run).

    Returns:
        A host name like ``ec2-1-2-3-4.eu-central-1.compute.amazonaws.com``,
        or None when no task is ready.
    """
    ecs = _client("ecs")
    arns = ecs.list_tasks(
        cluster=os.environ["CLUSTER"], serviceName=service_name(), desiredStatus="RUNNING"
    )["taskArns"]
    if not arns:
        return None
    tasks = ecs.describe_tasks(cluster=os.environ["CLUSTER"], tasks=arns)["tasks"]
    ready = [
        t for t in tasks if t.get("lastStatus") == "RUNNING" and t.get("healthStatus") == "HEALTHY"
    ]
    for task in sorted(ready, key=lambda t: t.get("startedAt") or 0, reverse=True):
        for attachment in task.get("attachments", []):
            details = {d["name"]: d["value"] for d in attachment.get("details", [])}
            eni = details.get("networkInterfaceId")
            if not eni:
                continue
            nics = _client("ec2").describe_network_interfaces(NetworkInterfaceIds=[eni])
            assoc = nics["NetworkInterfaces"][0].get("Association", {})
            if assoc.get("PublicDnsName"):
                return str(assoc["PublicDnsName"])
    return None


def activity_count(minutes: int) -> float:
    """Count signed-in user activity signals over the last minutes.

    The app logs ``LEDGERAX_ACTIVITY`` for signed-in requests (at most once a
    minute per process) and a CloudWatch Logs metric filter turns that into
    a metric. Health checks, bots and the sign-in page do not count.

    Args:
        minutes: Look-back window.

    Returns:
        The number of signals (0 means idle).
    """
    end = _now()
    stats = _client("cloudwatch").get_metric_statistics(
        Namespace=os.environ["ACTIVITY_NAMESPACE"],
        MetricName=os.environ["ACTIVITY_METRIC"],
        StartTime=end - timedelta(minutes=minutes),
        EndTime=end,
        Period=minutes * 60,
        Statistics=["Sum"],
    )
    return float(sum(p["Sum"] for p in stats["Datapoints"]))


# ----------------------------------------------------------------------- actions


def reconcile() -> dict[str, Any]:
    """Move the real resources one step towards the wanted state.

    Asleep: scale to 0 and stop the database once it is available (this also
    undoes RDS's automatic restart after 7 days). Awake: start the database,
    and scale up once it is available.

    Returns:
        A status summary for the page and the logs; ``host`` is set when the
        app is ready.
    """
    state = get_state()
    db = db_status()
    count = desired_count()
    host = None
    if state["state"] == ASLEEP:
        if count:
            set_desired_count(0)
            count = 0
        if db == "available":
            stop_db()
            db = "stopping"
    else:
        if db == "stopped":
            start_db()
            db = "starting"
        if db == "available" and count == 0:
            count = int(os.environ["DESIRED_COUNT"])
            set_desired_count(count)
        if db == "available" and count:
            host = serving_host()
    return {**state, "db": db, "tasks": count, "host": host}


def wake(by: str) -> dict[str, Any]:
    """Ask staging to wake up.

    Args:
        by: Who asked.

    Returns:
        The status after the first step.
    """
    if get_state()["state"] != AWAKE:
        set_state(AWAKE, by)
    return reconcile()


def sleep(by: str) -> dict[str, Any]:
    """Put staging to sleep.

    Args:
        by: Who asked.

    Returns:
        The status after the first step.
    """
    if get_state()["state"] != ASLEEP:
        set_state(ASLEEP, by)
    return reconcile()


def check() -> dict[str, Any]:
    """Scheduled every few minutes: reconcile, then sleep if idle.

    Idle means awake for at least ``IDLE_MINUTES`` and no signed-in activity
    in that window. ``IDLE_MINUTES`` 0 turns idle sleep off.

    Returns:
        The status.
    """
    status = reconcile()
    if status["state"] != AWAKE:
        return status
    idle = int(os.environ["IDLE_MINUTES"])
    if not idle:
        return status
    awake_for = _now() - datetime.fromisoformat(status["since"])
    if awake_for >= timedelta(minutes=idle) and activity_count(idle) == 0:
        return sleep(f"no activity for {idle} minutes")
    return status


# --------------------------------------------------------------------- web page


def app_url(host: str, path: str = "/", query: str = "") -> str:
    """Build the address of the app on a task.

    Args:
        host: The task's public DNS name.
        path: Path to open.
        query: Raw query string, without ``?``.

    Returns:
        ``http://host:8000/path?query``.
    """
    return f"http://{host}:{os.environ['APP_PORT']}{path}" + (f"?{query}" if query else "")


def _page(status: dict[str, Any]) -> str:
    """Render the wake/status page.

    Args:
        status: From :func:`reconcile` (or the stored state when asleep).

    Returns:
        HTML.
    """
    asleep = status["state"] == ASLEEP
    if asleep:
        title, body = (
            "Staging is asleep",
            (
                "It is asleep to save cost. All saved data is kept. "
                "Waking takes about 5 to 10 minutes (the database starts first)."
            ),
        )
        button = '<form method="post" action="/wake"><button>Wake staging</button></form>'
    elif not status.get("host"):
        title, body = (
            "Staging is waking up",
            (
                f"Database: {html.escape(str(status.get('db')))}. "
                f"Web tasks: {status.get('tasks')}. This page refreshes itself and "
                "opens the app when it is ready. You will need to sign in again."
            ),
        )
        button = ""
    else:
        title, body = (
            "Staging is awake",
            (
                "Press Sleep now when you are done (or Sleep staging in the app). "
                "It also sleeps every night. Saved data is kept."
            ),
        )
        button = (
            f'<p><a href="{html.escape(app_url(status["host"]))}">Open the app</a></p>'
            '<form method="post" action="/sleep"><button>Sleep now</button></form>'
        )
    since = html.escape(f"{status.get('since', '')} ({status.get('by', '')})")
    refresh = (
        '<meta http-equiv="refresh" content="10">' if not asleep and not status.get("host") else ""
    )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">{refresh}<title>Ledgerax staging: {title}</title>
<style>body{{font-family:system-ui,sans-serif;background:#f6f7fb;color:#1f2433;display:grid;
place-items:center;min-height:100vh;margin:0}}main{{background:#fff;border-radius:12px;
padding:2rem 2.5rem;max-width:30rem;box-shadow:0 1px 3px #0002}}h1{{font-size:1.25rem;
margin-top:0}}button{{background:#3d4df5;color:#fff;border:0;border-radius:8px;
padding:.6rem 1.2rem;font-size:1rem;cursor:pointer}}small{{color:#6b7280}}</style></head>
<body><main><h1>{title}</h1><p>{body}</p>{button}
<p><small>State since {since}</small></p></main></body></html>"""


def _response(status_code: int, body: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    """Build a Lambda function URL response.

    Args:
        status_code: HTTP status.
        body: Response body.
        headers: Extra headers.

    Returns:
        The response.
    """
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "text/html; charset=utf-8",
            "Cache-Control": "no-store",
            **(headers or {}),
        },
        "body": body,
    }


def http(event: dict[str, Any]) -> dict[str, Any]:
    """Serve the staging link (a Lambda function URL; its address never changes).

    * ``GET /status``: this page, also when staging is awake.
    * ``POST /wake`` and ``POST /sleep``: the buttons. GET never changes the
      wanted state, so crawlers cannot wake staging.
    * ``GET /healthz``: redirect to the app's health check when it is ready,
      503 otherwise (the deploy workflow follows it).
    * Any other GET: when the app is ready, redirect to the same path on the
      current task; otherwise show the asleep/waking page.

    Args:
        event: The function URL event (payload version 2.0).

    Returns:
        The response.
    """
    path = event.get("rawPath", "/")
    query = event.get("rawQueryString", "")
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    if method == "POST" and path in ("/wake", "/sleep"):
        (wake if path == "/wake" else sleep)("staging link")
        return _response(303, "", {"Location": "/status"})
    state = get_state()
    # Asleep: answer from the stored state only, so stray traffic costs no API calls.
    status: dict[str, Any] = state if state["state"] == ASLEEP else reconcile()
    host = status.get("host")
    if path == "/healthz":
        if host:
            return _response(302, "", {"Location": app_url(host, path)})
        return _response(
            503, json.dumps({"status": status["state"]}), {"Content-Type": "application/json"}
        )
    if host and path != "/status":
        return _response(302, "", {"Location": app_url(host, path, query)})
    return _response(200, _page(status))


def handler(event: dict[str, Any], _context: object) -> Any:
    """Lambda entry point for the staging link and the schedules.

    Args:
        event: A function URL request or
            ``{"action": "check" | "sleep" | "wake" | "status"}``.
        _context: Unused.

    Returns:
        An HTTP response, or the status dict.
    """
    if "http" in event.get("requestContext", {}):
        return http(event)
    action = event.get("action", "check")
    by = event.get("by", "schedule")
    result = {
        "check": check,
        "status": reconcile,
        "sleep": lambda: sleep(by),
        "wake": lambda: wake(by),
    }[action]()
    print(json.dumps({"action": action, **result}))
    return result


# --------------------------------------------------------- deploy custom resource


def on_event(event: dict[str, Any], _context: object) -> dict[str, Any]:
    """Custom resource: wake staging before a deploy rolls out a new version.

    The resource's properties include the image tag, so this runs on every
    deploy. It marks staging awake and starts the database; CloudFormation then
    sets the service's task count back to the configured value.

    Args:
        event: CloudFormation custom resource event.
        _context: Unused.

    Returns:
        The physical resource id.
    """
    if event["RequestType"] in ("Create", "Update"):
        set_state(AWAKE, "deploy")
        if db_status() == "stopped":
            start_db()
    return {"PhysicalResourceId": "staging-power"}


def is_complete(event: dict[str, Any], _context: object) -> dict[str, Any]:
    """Custom resource: done once the database is available.

    Args:
        event: CloudFormation custom resource event.
        _context: Unused.

    Returns:
        ``{"IsComplete": bool}``.
    """
    if event["RequestType"] == "Delete":
        return {"IsComplete": True}
    status = db_status()
    if status == "stopped":  # it was still stopping when on_event ran
        start_db()
    return {"IsComplete": status == "available"}
