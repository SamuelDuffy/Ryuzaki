"""Run the frozen ASF panel with an exclusive, resumable local execution lease."""

import fcntl
import os
import subprocess
import sys
from datetime import UTC, datetime

from experiments.x26.asf_materialize import PARTITIONS, directory, load


def main() -> None:
    load()
    root = directory()
    root.mkdir(parents=True, exist_ok=True)
    logs = root / "logs"
    logs.mkdir(exist_ok=True)
    offline = {
        **os.environ,
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "TOKENIZERS_PARALLELISM": "false",
        "OPENBLAS_NUM_THREADS": "1",
    }
    with (root / "execution.lock").open("a") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def execute(label: str, module: str, *args: str) -> None:
            output = logs / f"{label}.log"
            print(datetime.now(UTC).isoformat(), label, output, flush=True)
            with output.open("a", encoding="utf-8") as stream:
                result = subprocess.run(
                    [sys.executable, "-m", f"experiments.x26.{module}", *args],
                    env=offline,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    pass_fds=(lease.fileno(),),
                    check=False,
                )
            if result.returncode:
                raise SystemExit(f"{label} failed (exit {result.returncode}); see {output}")

        execute("materialize", "asf_materialize", "materialize")
        for phase in PARTITIONS:
            for arm in ("luar32", "luar128", "style128"):
                execute(f"{phase}-{arm}", "asf_embed", phase, arm)
            execute(f"{phase}-core-scores", "asf_score", phase, "--basic-only")
            for arm in ("star512", "modern4096", "multilingual512"):
                execute(f"{phase}-{arm}", "asf_embed", phase, arm)
            execute(f"{phase}-complete", "asf_score", phase)
            verify_args = ("--calibration-only",) if phase == "calibration" else ()
            execute(f"{phase}-verify", "asf_score", "verify", *verify_args)
        print("Verified complete frozen ASF calibration and confirmation", flush=True)


if __name__ == "__main__":
    main()
