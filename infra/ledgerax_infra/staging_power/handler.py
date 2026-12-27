"""Put staging to sleep when nobody uses it, and wake it on request.

STAGING ONLY, NEVER FOR PRODUCTION. ``config.load`` refuses ``sleep_when_idle``
for ``prod``. See ``docs/operations/staging-sleep.md``.

Staging has no load balancer. Asleep means the ECS service runs 0 tasks and
the RDS instance is stopped. The "staging link" (this function's URL, which
never changes) shows a Wake button while asleep, and redirects to the running
task's public address while awake. The wanted state is kept in an SSM
parameter; :func:`reconcile` moves the real resources towards it and is safe to
call any number of times.

With a domain (``docs/operations/staging-domain.md``), CloudFront serves
``https://<domain>``: this function keeps the running task's host name in a
CloudFront KeyValueStore (``app_host``), a CloudFront Function routes each
request there, and requests go to this function (the Wake page) while there is
none. The function URL then redirects to the domain instead of the task.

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
#: KeyValueStore key the CloudFront Function reads (see ``edge_router.js``).
ROUTE_KEY = "app_host"
#: Path prefix of this page behind CloudFront (``https://<domain>/_staging/…``).
EDGE_PREFIX = "/_staging"
#: Header CloudFront adds on requests it sends here (origin custom header).
EDGE_HEADER = "x-ledgerax-edge"
#: Wait before confirming a written route: longer than this function's timeout, so
#: a run that was racing with the write has finished.
ROUTE_SETTLE = timedelta(seconds=60)
#: How long a confirmed route is trusted without asking the KeyValueStore again.
ROUTE_TRUST = timedelta(hours=24)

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


# ------------------------------------------------------------- CloudFront route


def _remembered_route(arn: str) -> dict[str, Any] | None:
    """Read the route this function last saw in, or wrote to, the KeyValueStore.

    Args:
        arn: The current KeyValueStore's ARN.

    Returns:
        ``{"kvs": ARN, "host": host or None, "changed": ISO time,
        "checked": ISO time or None}``, or None when nothing usable is
        remembered (first run, or the store was replaced).
    """
    ssm = _client("ssm")
    try:
        raw = ssm.get_parameter(Name=os.environ["ROUTE_PARAM"])["Parameter"]["Value"]
    except ssm.exceptions.ParameterNotFound:
        return None
    route = dict(json.loads(raw))
    return route if route.get("kvs") == arn else None


def _remember_route(arn: str, host: str | None, changed: str, checked: str | None) -> None:
    """Store the route in SSM (standard parameters are free, unlike KeyValueStore calls).

    Args:
        arn: The KeyValueStore's ARN.
        host: The host name in the store, or None when the key is absent.
        changed: When the route was last written, ISO time.
        checked: When the store was last seen to hold it, ISO time; None right
            after a write (a later run confirms it).
    """
    value = {"kvs": arn, "host": host, "changed": changed, "checked": checked}
    _client("ssm").put_parameter(
        Name=os.environ["ROUTE_PARAM"], Value=json.dumps(value), Type="String", Overwrite=True
    )


def publish_route(host: str | None) -> None:
    """Point the staging domain at a task, or at the Wake page.

    Does nothing without a domain (no ``KVS_ARN``). Every KeyValueStore API call
    is billed ($1 per 1,000), so the last route is remembered in SSM and the
    store is called only when the route changes, once more after a change (two
    runs may have raced), and once a day as a safety net.

    Args:
        host: The ready task's public DNS name, or None (asleep or waking):
            then the key is removed and CloudFront shows the Wake page.
    """
    arn = os.environ.get("KVS_ARN")
    if not arn:
        return
    now = _now()
    known = _remembered_route(arn)
    if known and known["host"] == host:
        if known["checked"]:
            if now - datetime.fromisoformat(known["checked"]) < ROUTE_TRUST:
                return
        elif now - datetime.fromisoformat(known["changed"]) < ROUTE_SETTLE:
            return  # too early to confirm; the 5-minute check will
    kvs = _client("cloudfront-keyvaluestore")
    try:
        value = kvs.get_key(KvsARN=arn, Key=ROUTE_KEY).get("Value")
    except kvs.exceptions.ResourceNotFoundException:
        value = None
    if value == host:
        _remember_route(arn, host, known["changed"] if known else now.isoformat(), now.isoformat())
        return
    # GetKey returns no ETag; writes need the store's current one.
    etag = kvs.describe_key_value_store(KvsARN=arn)["ETag"]
    if host:
        kvs.put_key(KvsARN=arn, Key=ROUTE_KEY, Value=host, IfMatch=etag)
    else:
        kvs.delete_key(KvsARN=arn, Key=ROUTE_KEY, IfMatch=etag)
    _remember_route(arn, host, now.isoformat(), None)
    print(json.dumps({"route": host}))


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
    try:
        publish_route(host)
    except Exception as err:  # the page must keep working; the next check retries
        print(json.dumps({"route_error": repr(err)}))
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
    """Build the address of the app.

    Args:
        host: The task's public DNS name.
        path: Path to open.
        query: Raw query string, without ``?``.

    Returns:
        ``https://<domain>/path?query`` when staging has a domain (the task
        itself only accepts CloudFront), else ``http://host:8000/path?query``.
    """
    base = os.environ.get("PUBLIC_URL") or f"http://{host}:{os.environ['APP_PORT']}"
    return base.rstrip("/") + path + (f"?{query}" if query else "")


def _page(status: dict[str, Any], prefix: str = "", opening: bool = False) -> str:
    """Render the wake/status page.

    Args:
        status: From :func:`reconcile` (or the stored state when asleep).
        prefix: Path prefix of this page's buttons (``/_staging`` behind
            CloudFront, empty on the function URL).
        opening: Behind CloudFront, after Wake or a visit while asleep: when
            the app is ready, go to it (``/``) by itself instead of linking.

    Returns:
        HTML.
    """
    asleep = status["state"] == ASLEEP
    opening = opening and not asleep and bool(status.get("host"))
    if opening:
        title, body = (
            "Staging is awake",
            "Opening the app. If this page stays, reload it in a few seconds.",
        )
        button = ""
    elif asleep:
        title, body = (
            "Staging is asleep",
            (
                "It is asleep to save cost. All saved data is kept. "
                "Waking takes about 5 to 10 minutes (the database starts first)."
            ),
        )
        button = f'<form method="post" action="{prefix}/wake"><button>Wake staging</button></form>'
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
            f'<form method="post" action="{prefix}/sleep"><button>Sleep now</button></form>'
        )
    since = html.escape(f"{status.get('since', '')} ({status.get('by', '')})")
    refresh = ""
    if opening:
        # A few seconds so CloudFront has the new route (else it sends us back here).
        refresh = '<meta http-equiv="refresh" content="3;url=/">'
    elif not asleep and not status.get("host"):
        refresh = '<meta http-equiv="refresh" content="10">'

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

    Behind CloudFront (staging domain) only ``/_staging/…`` reaches this
    function: the CloudFront Function sends every other request to the app,
    or, while there is no app, to ``/_staging/status?go=1``. It never
    redirects to the task itself.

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
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    edge = headers.get(EDGE_HEADER) == "1"
    prefix = EDGE_PREFIX if edge else ""
    if edge and (path == EDGE_PREFIX or path.startswith(EDGE_PREFIX + "/")):
        path = path[len(EDGE_PREFIX) :] or "/"
    if method == "POST" and path in ("/wake", "/sleep"):
        (wake if path == "/wake" else sleep)("staging link")
        # Behind CloudFront the status page opens the app by itself once it is ready.
        after = f"{prefix}/status?go=1" if edge and path == "/wake" else f"{prefix}/status"
        return _response(303, "", {"Location": after})
    state = get_state()
    # Asleep: answer from the stored state only, so stray traffic costs no API calls.
    status: dict[str, Any] = state if state["state"] == ASLEEP else reconcile()
    host = status.get("host")
    if edge:
        if path == "/healthz":
            return _response(
                503, json.dumps({"status": status["state"]}), {"Content-Type": "application/json"}
            )
        # 503 for the app's own paths: not the real page yet (and not for crawlers).
        code = 200 if path == "/status" else 503
        go = "go=1" in query.split("&")
        return _response(code, _page(status, prefix, opening=go))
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
