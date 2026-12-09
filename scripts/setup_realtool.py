"""Bootstrap isolated services without displaying or archiving credentials."""

import os
import secrets
import subprocess
import time

import httpx2
from paper_experiment import ROOT


def main():
    private = ROOT / "artifacts/realtool-private"
    private.mkdir(exist_ok=True)
    cred = private / "local-password.txt"
    if not cred.exists():
        cred.write_text(secrets.token_urlsafe(32), "utf-8")
    password = cred.read_text("utf-8")
    child = {**os.environ, "PRAXIS_REALTOOL_PASSWORD": password}
    compose = [
        "docker",
        "compose",
        "--env-file",
        ".env",
        "-f",
        "deploy/paper-compose.yml",
        "-f",
        "deploy/realtool-compose.yml",
        "-p",
        "praxis-realtool-20261013",
    ]
    subprocess.run(
        compose + ["up", "-d", "postgres", "redis", "api", "worker", "gitea", "bridge"],
        cwd=ROOT,
        env=child,
        check=True,
    )
    with httpx2.Client(trust_env=False, timeout=10) as c:
        for _ in range(40):
            try:
                r = c.get("http://127.0.0.1:18300/api/v1/version")
                if r.is_success:
                    break
            except httpx2.TransportError:
                pass
            time.sleep(1)
        else:
            raise RuntimeError("Gitea startup timeout")
        print("Gitea version", r.json())
        command = (
            'gitea admin user create --username reviewer --password "$GITEA_PASSWORD" '
            '--email reviewer@example.invalid --admin --must-change-password=false'
        )
        result = subprocess.run(
            [
                "docker",
                "exec",
                "--user",
                "git",
                "praxis-realtool-20261013-gitea-1",
                "sh",
                "-c",
                command,
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode and "already exists" not in (result.stdout + result.stderr):
            raise RuntimeError("Gitea user setup failed; inspect locally")
        repo = c.post(
            "http://127.0.0.1:18300/api/v1/user/repos",
            auth=("reviewer", password),
            json={"name": "review-tasks", "private": True, "auto_init": True},
        )
        assert repo.status_code in {201, 409}, repo.status_code
        print("Isolated repository ready")


if __name__ == "__main__":
    main()
