"""Sample CPU and resident container memory for a local Compose project."""

import argparse
import json
import re
import subprocess
from datetime import UTC, datetime
from statistics import median
from time import sleep

UNITS = {"B": 1, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4}


def docker(*arguments: str) -> str:
    return subprocess.check_output(["docker", *arguments], text=True, timeout=20).strip()


def memory_bytes(text: str) -> int:
    amount = text.split("/")[0].strip()
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([A-Za-z]+)", amount)
    if not match or match[2] not in UNITS:
        raise ValueError(f"Unexpected Docker memory unit: {amount}")
    return round(float(match[1]) * UNITS[match[2]])


def sample(project: str) -> dict:
    containers = docker(
        "ps",
        "--filter",
        f"label=com.docker.compose.project={project}",
        "--format",
        "{{.Names}}",
    ).splitlines()
    if not containers:
        raise ValueError(f"No running containers for {project}.")
    result = []
    for line in docker("stats", "--no-stream", "--format", "{{json .}}", *containers).splitlines():
        row = json.loads(line)
        result.append(
            {
                "service": row["Name"],
                "cpu_percent": float(row["CPUPerc"].rstrip("%")),
                "memory_bytes": memory_bytes(row["MemUsage"]),
            }
        )
    return {
        "at": datetime.now(UTC).isoformat(),
        "containers": result,
        "total_cpu_percent": round(sum(x["cpu_percent"] for x in result), 2),
        "total_memory_bytes": sum(x["memory_bytes"] for x in result),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--interval", type=float, default=3)
    args = parser.parse_args()
    if args.samples < 1 or args.interval < 0:
        parser.error("Choose a positive sample count and a nonnegative interval.")
    architecture, cpus, memory = docker(
        "info", "--format", "{{.Architecture}} {{.NCPU}} {{.MemTotal}}"
    ).split()
    samples = []
    for index in range(args.samples):
        if index:
            sleep(args.interval)
        samples.append(sample(args.project))
    print(
        json.dumps(
            {
                "project": args.project,
                "engine": {"arch": architecture, "cpus": int(cpus), "memory_bytes": int(memory)},
                "sample_interval_seconds": args.interval,
                "samples": samples,
                "median_cpu_percent": median(x["total_cpu_percent"] for x in samples),
                "peak_cpu_percent": max(x["total_cpu_percent"] for x in samples),
                "median_memory_bytes": median(x["total_memory_bytes"] for x in samples),
                "peak_memory_bytes": max(x["total_memory_bytes"] for x in samples),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
