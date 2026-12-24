"""Build a non-installing release bundle from immutable Git blobs (Python 3.10+)."""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile

from acceptance import check as check_stable_acceptance


def git(repo, *args):
    env = dict(os.environ, GIT_GRAFT_FILE=os.devnull)
    return subprocess.check_output(["git", "--no-replace-objects", "-C", str(repo), *args],
                                   stderr=subprocess.PIPE, env=env)


def allowed(path):
    return path in {
        "etc/init.d/home-gateway-telegram", "usr/bin/gateway",
        "usr/bin/home-gateway-ci-smoke",
    } or re.fullmatch(r"usr/lib/home-gateway/[a-z][a-z0-9-]*\.(sh|uc)", path)


def read_runtime(repo, commit, *, max_file_size=None):
    files = []
    entries = git(repo, "ls-tree", "-rlz", "--full-tree", commit, "--", "src/")
    for entry in entries.split(b"\0"):
        if not entry:
            continue
        header, raw_path = entry.split(b"\t", 1)
        mode, kind, oid, size = header.decode().split()
        path = raw_path.decode("utf-8").removeprefix("src/")
        if not allowed(path) or kind != "blob" or mode not in ("100644", "100755"):
            raise ValueError(f"Unsupported runtime entry: {path} ({mode}, {kind})")
        if path.startswith(("usr/bin/", "etc/init.d/")) and mode != "100755":
            raise ValueError(f"Entrypoint must be executable in Git: {path}")
        if max_file_size is not None and int(size) > max_file_size:
            raise ValueError(f"Runtime file too large: {path}")
        data = git(repo, "cat-file", "blob", oid)
        if b"\r" in data or b"\0" in data:
            raise ValueError(f"Runtime must be LF-only text: {path}")
        files.append((path, int(mode[-3:], 8), data))
    files.sort()
    required = {"usr/bin/gateway", "usr/bin/home-gateway-ci-smoke",
                "etc/init.d/home-gateway-telegram", "usr/lib/home-gateway/common.sh"}
    if not required.issubset({p for p, _, _ in files}):
        raise ValueError("Required runtime files are missing")
    common = next(data for p, _, data in files if p.endswith("/common.sh"))
    versions = re.findall(rb"^HG_VERSION='([0-9][A-Za-z0-9.+-]*)'$", common, re.M)
    if len(versions) != 1:
        raise ValueError("Expected one literal HG_VERSION in common.sh")
    return versions[0].decode(), files


def runtime_manifest(project, version, commit, timestamp, files):
    return {
        "schema_version": 1, "project": project,
        "version": version, "commit": commit, "commit_timestamp": timestamp,
        "files": [{"path": p, "mode": f"{mode:04o}", "size": len(data),
                   "sha256": hashlib.sha256(data).hexdigest()} for p, mode, data in files],
    }


def write_tar(destination, manifest_name, manifest, files):
    manifest_data = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    with tarfile.open(fileobj=destination, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for path, mode, data in [(manifest_name, 0o644, manifest_data)] + [
            ("payload/" + p, mode, data) for p, mode, data in files
        ]:
            info = tarfile.TarInfo(path)
            info.size, info.mode, info.mtime = len(data), mode, manifest["commit_timestamp"]
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            archive.addfile(info, io.BytesIO(data))
    return manifest_data


# Stable pre-release qualification supports a numeric triple only. SemVer build
# metadata does not make a release a prerelease; reject it until its protected
# qualification/release contract is explicitly supported.
STABLE_METADATA = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*')


def build(repo, ref, output):
    commit = git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    timestamp = int(git(repo, "show", "-s", "--format=%ct", commit))
    version, files = read_runtime(repo, commit)
    if STABLE_METADATA.fullmatch(version):
        raise ValueError('STABLE_BUILD_METADATA_UNSUPPORTED')
    if re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version):
        check_stable_acceptance(repo, commit, version)
    all_tags = git(repo, 'tag', '--points-at', commit).decode().splitlines()
    ref_tag = ref.removeprefix('refs/tags/')
    if any(STABLE_METADATA.fullmatch(tag.removeprefix('v')) for tag in (*all_tags, ref_tag)):
        raise ValueError('STABLE_BUILD_METADATA_UNSUPPORTED')
    stable_tags = {tag for tag in all_tags
                   if re.fullmatch(r'v?[0-9]+\.[0-9]+\.[0-9]+', tag)}
    if re.fullmatch(r'(?:refs/tags/)?v?[0-9]+\.[0-9]+\.[0-9]+', ref):
        stable_tags.add(ref.removeprefix('refs/tags/'))
    for tag in stable_tags:
        if version != tag.removeprefix('v'):
            raise ValueError('STABLE_TAG_RUNTIME_VERSION_MISMATCH')
        check_stable_acceptance(repo, commit, version)
    manifest = runtime_manifest("cudy-home-gateway", version, commit, timestamp, files)
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", filename="", mtime=0) as compressed:
        manifest_data = write_tar(compressed, "manifest.json", manifest, files)
    bundle = buffer.getvalue()
    name = f"cudy-home-gateway-{version}-{commit}.tar.gz"
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    paths = [output / name, output / (name + ".sha256"), output / (name + ".manifest.json")]
    if any(p.exists() for p in paths):
        raise ValueError("Output already exists; select a fresh output directory")
    paths[0].write_bytes(bundle)
    paths[1].write_text(hashlib.sha256(bundle).hexdigest() + "  " + name + "\n", encoding="ascii")
    paths[2].write_bytes(manifest_data)
    return paths[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--output", type=Path, default=Path("dist"))
    args = parser.parse_args()
    try:
        print(build(Path(__file__).resolve().parents[2], args.ref, args.output))
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Build failed: {error}\n")
