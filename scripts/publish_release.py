"""Publish a scanned Research Desk image under its Forgejo release version."""
import json
import os
import re
import subprocess
import tempfile
import time
import tomllib
import urllib.parse
import urllib.request
from pathlib import Path

REPO = "JustBeanie/research-desk"
PACKAGE = REPO.lower()
TAG_PATTERN = r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
DIGEST_PATTERN = r"sha256:[a-f0-9]{64}"


def command(*args, check=False, **kwargs):
    return subprocess.run(args, check=check, text=True, capture_output=True, timeout=90, **kwargs)


def git(*args):
    return command("git", *args, check=True).stdout.strip()


def api(server, token, path):
    request = urllib.request.Request(
        f"{server}/api/v1/repos/{REPO}/{path}", headers={"Authorization": f"token {token}"}
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def validated_commit(server, token, tag):
    if not re.fullmatch(TAG_PATTERN, tag):
        raise SystemExit("Release tag must be vMAJOR.MINOR.PATCH.")
    commit = git("rev-parse", f"refs/tags/{tag}^{{commit}}")
    git("merge-base", "--is-ancestor", commit, "origin/main")
    version = tomllib.loads(git("show", f"{commit}:pyproject.toml"))["project"]["version"]
    if tag != "v" + version:
        raise SystemExit("The release tag must match the tagged project's version.")
    release = api(server, token, f"releases/tags/{tag}")
    if release["tag_name"] != tag or release["draft"] or release["prerelease"]:
        raise SystemExit("A published stable Forgejo release is required.")
    statuses = api(server, token, f"commits/{commit}/status")["statuses"]
    validation = [entry for entry in statuses if entry["context"] == "validate"]
    if not validation or max(validation, key=lambda s: s["id"])["status"] != "success":
        raise SystemExit("Forgejo validate must pass for the exact release commit.")
    return commit


def scanned_image(commit):
    source = f"docker://ghcr.io/{PACKAGE}:sha-{commit}"
    for attempt in range(31):
        result = command("skopeo", "inspect", "--no-tags", "--format", "{{.Digest}}", source)
        if result.returncode == 0:
            digest = result.stdout.strip()
            if not re.fullmatch(DIGEST_PATTERN, digest):
                raise SystemExit("GHCR returned an invalid image digest.")
            pinned = f"docker://ghcr.io/{PACKAGE}@{digest}"
            config = json.loads(command("skopeo", "inspect", "--config", pinned, check=True).stdout)
            if config["config"]["Labels"]["org.opencontainers.image.revision"] != commit:
                raise SystemExit("The scanned image revision does not match the release commit.")
            return pinned, digest
        if attempt == 0:
            print("Waiting for the GitHub CI image for the exact release commit.", flush=True)
        if attempt < 30:
            time.sleep(15)
    raise SystemExit("No scanned image was published by GitHub CI for the release commit.")


def publish():
    server = os.environ["CI_SERVER"].rstrip("/")
    endpoint = urllib.parse.urlsplit(server)
    if endpoint.scheme != "https" or endpoint.path or endpoint.username or not endpoint.hostname:
        raise SystemExit("Forgejo must use an HTTPS origin.")
    tag = os.environ["RELEASE_TAG"]
    commit = validated_commit(server, os.environ["CI_TOKEN"], tag)
    source, digest = scanned_image(commit)
    target = f"{endpoint.netloc}/{PACKAGE}:{tag}"
    with tempfile.TemporaryDirectory(prefix="research-desk-release-") as work:
        auth = Path(work) / "auth.json"
        token = os.environ["REGISTRY_TOKEN"]
        if not token:
            raise SystemExit("RELEASE_REGISTRY_TOKEN is missing.")
        command(
            "skopeo", "login", "--authfile", str(auth), "--username", "JustBeanie",
            "--password-stdin", endpoint.netloc, input=token + "\n", check=True,
        )
        inspect = [
            "skopeo", "inspect", "--authfile", str(auth), "--no-tags",
            "--format", "{{.Digest}}", f"docker://{target}",
        ]
        existing = command(*inspect)
        if existing.returncode == 0:
            if existing.stdout.strip() != digest:
                raise SystemExit(f"Refusing to replace published version {tag}.")
        elif "manifest unknown" in existing.stderr.lower():
            command(
                "skopeo", "copy", "--quiet", "--all", "--preserve-digests",
                "--dest-authfile", str(auth), source, f"docker://{target}", check=True,
            )
        else:
            raise SystemExit("Unable to verify the existing Forgejo tag.")
        if command(*inspect, check=True).stdout.strip() != digest:
            raise SystemExit("The published image digest could not be verified.")
    message = f"Published {target}@{digest} from {commit}."
    print(message)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as output:
            output.write(message + "\n")


if __name__ == "__main__":
    try:
        publish()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"{exc.cmd[0]} {exc.cmd[1]} failed: {exc.stderr.strip()}") from None
