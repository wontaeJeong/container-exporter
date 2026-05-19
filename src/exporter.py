import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import docker
from prometheus_client import CollectorRegistry, generate_latest
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.exposition import CONTENT_TYPE_LATEST


LISTEN_ADDR = "0.0.0.0"
LISTEN_PORT = 9487

BASE_LABELS = ["name", "image", "compose_project", "compose_service"]
STATE_LABELS = [
    "created",
    "running",
    "paused",
    "restarting",
    "removing",
    "exited",
    "dead",
    "unknown",
]
HEALTH_LABELS = ["none", "starting", "healthy", "unhealthy", "unknown"]


def log_error(message, error):
    print(
        json.dumps(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "level": "error",
                "message": message,
                "error": str(error),
            }
        ),
        file=sys.stderr,
        flush=True,
    )


def normalize_name(inspect_data, summary):
    name = inspect_data.get("Name", "")
    if name:
        return name.lstrip("/")

    names = summary.get("Names") or []
    if names:
        return str(names[0]).lstrip("/")

    return inspect_data.get("Id", summary.get("Id", ""))[:12]


def normalized_value(value, allowed_values):
    if value in allowed_values:
        return value
    return "unknown"


def container_values(inspect_data, summary):
    state = inspect_data.get("State") or {}
    config = inspect_data.get("Config") or {}
    labels = config.get("Labels") or {}

    name = normalize_name(inspect_data, summary)
    image = config.get("Image") or summary.get("Image", "")
    compose_project = labels.get("com.docker.compose.project", "")
    compose_service = labels.get("com.docker.compose.service", "")

    status = normalized_value(state.get("Status"), STATE_LABELS)
    health_data = state.get("Health")
    if health_data is None:
        health = "none"
    else:
        health = normalized_value(health_data.get("Status"), HEALTH_LABELS)

    restart_count = inspect_data.get("RestartCount", 0)
    exit_code = state.get("ExitCode", 0)

    return {
        "base_labels": [name, image, compose_project, compose_service],
        "state": status,
        "health": health,
        "running": 1 if status == "running" else 0,
        "restart_count": restart_count,
        "exit_code": exit_code,
    }


class DockerContainerCollector:
    def __init__(self, exclude_name_regex):
        self.client = docker.APIClient()
        self.exclude_name_regex = exclude_name_regex

    def collect(self):
        started_at = time.monotonic()
        scrape_success = 1

        running = GaugeMetricFamily(
            "docker_container_running",
            "Whether the Docker container state status is running.",
            labels=BASE_LABELS,
        )
        state = GaugeMetricFamily(
            "docker_container_state",
            "One-hot Docker container state status.",
            labels=BASE_LABELS + ["state"],
        )
        health = GaugeMetricFamily(
            "docker_container_health_status",
            "One-hot Docker container health status.",
            labels=BASE_LABELS + ["health"],
        )
        restart_count = GaugeMetricFamily(
            "docker_container_restart_count",
            "Docker container restart count.",
            labels=BASE_LABELS,
        )
        exit_code = GaugeMetricFamily(
            "docker_container_exit_code",
            "Docker container state exit code.",
            labels=BASE_LABELS,
        )

        try:
            summaries = self.client.containers(all=True)
            for summary in summaries:
                inspect_data = self.client.inspect_container(summary["Id"])
                values = container_values(inspect_data, summary)

                if self.exclude_name_regex and self.exclude_name_regex.search(values["base_labels"][0]):
                    continue

                running.add_metric(values["base_labels"], values["running"])

                for candidate in STATE_LABELS:
                    state.add_metric(
                        values["base_labels"] + [candidate],
                        1 if values["state"] == candidate else 0,
                    )

                for candidate in HEALTH_LABELS:
                    health.add_metric(
                        values["base_labels"] + [candidate],
                        1 if values["health"] == candidate else 0,
                    )

                restart_count.add_metric(values["base_labels"], values["restart_count"])
                exit_code.add_metric(values["base_labels"], values["exit_code"])
        except Exception as error:
            scrape_success = 0
            log_error("docker container scrape failed", error)

        scrape_duration = time.monotonic() - started_at
        success = GaugeMetricFamily(
            "docker_container_scrape_success",
            "Whether the last Docker container scrape succeeded.",
        )
        duration = GaugeMetricFamily(
            "docker_container_scrape_duration_seconds",
            "Duration of the last Docker container scrape in seconds.",
        )
        success.add_metric([], scrape_success)
        duration.add_metric([], scrape_duration)

        yield running
        yield state
        yield health
        yield restart_count
        yield exit_code
        yield success
        yield duration


class Handler(BaseHTTPRequestHandler):
    registry = None

    def do_GET(self):
        if self.path == "/healthz":
            body = b"ok\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/metrics":
            body = generate_latest(self.registry)
            self.send_response(200)
            self.send_header("Content-Type", CONTENT_TYPE_LATEST)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_response(404)
        self.end_headers()

    def log_message(self, format, *args):
        return


def exclude_regex_from_env():
    pattern = os.getenv("EXCLUDE_NAME_REGEX", "")
    if not pattern:
        return None
    return re.compile(pattern)


def main():
    registry = CollectorRegistry()
    registry.register(DockerContainerCollector(exclude_regex_from_env()))
    Handler.registry = registry

    server = ThreadingHTTPServer((LISTEN_ADDR, LISTEN_PORT), Handler)
    print(f"listening on {LISTEN_ADDR}:{LISTEN_PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
