"""Shared lifecycle checks for Docker scenario tests."""

import subprocess
from contextlib import contextmanager


def container_exists(backend, name):
    # Include stopped containers, and ignore concurrent sessions.
    result = subprocess.run(
        [*backend.cli, "ps", "-aq", "--filter", f"name=^/{name}$"],
        env=backend.env,
        capture_output=True,
        check=True,
        timeout=10,
    )
    return bool(result.stdout.strip())


@contextmanager
def running_sketch(test, lab, language, code):
    revision = lab.set_code(language, code, 0)["code_revision"]
    cursor = lab.snapshot()["cursor"]
    started = lab.start("run", revision)
    test.assertEqual(started["status"], "running", started)
    run = started["run_id"]
    with lab.lock:
        test.assertIsNotNone(lab.job, lab.last)
        name = lab.job.name
    try:
        test.assertTrue(container_exists(lab.backend, name), "Missing live container")
        yield run, cursor
    finally:
        if lab.snapshot()["status"]["run_id"] == run:
            lab.stop(run)
        test.assertFalse(container_exists(lab.backend, name), f"Leaked container {name}")
