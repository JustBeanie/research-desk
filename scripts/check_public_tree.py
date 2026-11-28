"""Reject tracked lab configuration and key material before mirroring."""
import re
import subprocess
import sys
from pathlib import PurePosixPath

FORBIDDEN_SUFFIXES = {".key", ".pem", ".crt", ".cer", ".p12", ".pfx", ".pub", ".kubeconfig"}
FORBIDDEN = (
    re.compile(rb"-----BEGIN [A-Z0-9 ]*(?:PRIVATE KEY|PUBLIC KEY|CERTIFICATE)-----"),
    re.compile(rb"(?:ssh-(?:rsa|ed25519)|ecdsa-sha2-nistp\d+)[ \t]+[A-Za-z0-9+/]{20,}"),
    re.compile(rb"(?i)(?:[a-z0-9-]+\.)+beanie\.zip\b"),
    re.compile(rb"\b(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})\b"),
)


def git(*args):
    return subprocess.check_output(["git", *args])


def main():
    refs = [sys.argv[1]] if len(sys.argv) == 2 else git("rev-list", "--all").decode().splitlines()
    errors = set()
    checked = set()
    for ref in refs:
        for entry in git("ls-tree", "-r", "-z", ref).split(b"\0"):
            if not entry:
                continue
            metadata, _, path_bytes = entry.partition(b"\t")
            _, kind, digest = metadata.decode().split()
            path = PurePosixPath(path_bytes.decode())
            if kind != "blob" or path.suffix.lower() in FORBIDDEN_SUFFIXES or (
                path.name.startswith(".env") and path.name != ".env.example"
            ):
                errors.add(str(path))
            if kind == "blob" and digest not in checked:
                checked.add(digest)
                if any(pattern.search(git("cat-file", "blob", digest)) for pattern in FORBIDDEN):
                    errors.add(str(path))
    for error in sorted(errors):
        print(f"Public source guard rejected {error}", file=sys.stderr)
    return bool(errors)


if __name__ == "__main__":
    sys.exit(main())
