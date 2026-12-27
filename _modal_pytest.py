import subprocess

import modal

app = modal.App("strike-pytest")
image = modal.Image.from_dockerfile("Dockerfile")


@app.function(image=image, timeout=2400, cpu=2.0, memory=4096)
def run_suite() -> int:
    proc = subprocess.run(
        ["python", "-m", "pytest", "core_agent/tests/", "-q"],
        cwd="/app",
        capture_output=True,
        text=True,
    )
    print(proc.stdout[-30000:])
    print(proc.stderr[-5000:])
    return proc.returncode


@app.local_entrypoint()
def main() -> None:
    code = run_suite.remote()
    print(f"PYTEST_EXIT={code}")
