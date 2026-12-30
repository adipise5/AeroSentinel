"""Verify a local API→worker trace with an isolated simulation."""

import argparse
import json
from pathlib import Path
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


client = build_opener(ProxyHandler({}), NoRedirect())


def local(origin: str) -> str:
    url = urlsplit(origin)
    if (
        url.scheme != "http"
        or url.hostname not in {"localhost", "127.0.0.1", "::1"}
        or url.username
        or url.password
        or url.path not in {"", "/"}
        or url.query
        or url.fragment
    ):
        raise ValueError("Use loopback HTTP origins.")
    return origin.rstrip("/")


def get_json(url: str) -> dict:
    with client.open(url, timeout=5) as response:
        return json.load(response)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8080")
    parser.add_argument("--jaeger", default="http://127.0.0.1:16686")
    parser.add_argument("--operator-key-file", required=True, type=Path)
    args = parser.parse_args()
    api, jaeger = local(args.api), local(args.jaeger)
    token = args.operator_key_file.read_text().strip()
    trace = uuid4().hex
    parent = uuid4().hex[:16]
    correlation = f"observability-{uuid4().hex[:12]}"
    request = Request(
        f"{api}/v1/simulations",
        headers={
            "X-API-Key": token,
            "Content-Type": "application/json",
            "Idempotency-Key": correlation,
            "traceparent": f"00-{trace}-{parent}-01",
            "X-Request-ID": correlation,
        },
        data=json.dumps({"scenario": "missing", "seed": 0}).encode(),
    )
    with client.open(request, timeout=10) as response:
        if response.status != 202 or response.headers.get("X-Request-ID") != correlation:
            raise RuntimeError("Simulation response did not preserve the correlation ID.")
        job = json.load(response)

    expected = {"POST /v1/simulations", "job.consume", "monitor.window"}
    deadline = monotonic() + 60
    while monotonic() < deadline:
        try:
            traces = get_json(f"{jaeger}/api/traces/{trace}")["data"]
        except HTTPError as exc:
            if exc.code != 404:
                raise
        else:
            operations = {span["operationName"] for record in traces for span in record["spans"]}
            if expected <= operations:
                services = {
                    proc["serviceName"]
                    for record in traces
                    for proc in record["processes"].values()
                }
                if {"aerosentinel-serve", "aerosentinel-worker"} <= services:
                    print(
                        json.dumps(
                            {
                                "trace_id": trace,
                                "correlation_id": correlation,
                                "job_id": job["id"],
                                "operations": sorted(operations),
                                "services": sorted(services),
                            },
                            indent=2,
                        )
                    )
                    return
        sleep(1)
    raise RuntimeError("Jaeger did not show the complete API and worker trace within 60 seconds.")


if __name__ == "__main__":
    main()
