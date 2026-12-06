"""Artefact bytes (deck.pptx, trace.html, *.json): a local directory in dev, S3-compatible storage in prod.

Keys are `<run_id>/<name>`. The local store maps a key to `<root>/<run_id>/<name>`, i.e. exactly the old
`runs/<id>/` layout, so dev mode and run history are unchanged.
"""

from __future__ import annotations

import hashlib
import mimetypes
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Protocol

from .store import valid_run_id

CONTENT_TYPES = {
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".pdf": "application/pdf",
    ".html": "text/html",
    ".json": "application/json",
    ".jsonl": "application/x-ndjson",
    ".yaml": "application/yaml",
}


def content_type(name: str) -> str:
    return CONTENT_TYPES.get(Path(name).suffix) or mimetypes.guess_type(name)[0] or "application/octet-stream"


def key_for(run_id: str, name: str) -> str:
    if not valid_run_id(run_id) or "/" in name or name.startswith(".") or not name:
        raise ValueError(f"invalid artefact key {run_id}/{name}")
    return f"{run_id}/{name}"


def file_meta(path: Path, key: str) -> dict[str, Any]:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return {
        "name": path.name,
        "key": key,
        "size": path.stat().st_size,
        "sha256": h.hexdigest(),
        "content_type": content_type(path.name),
    }


class ObjectStore(Protocol):
    kind: str

    def put_file(self, key: str, path: Path) -> None: ...
    def put_bytes(self, key: str, data: bytes) -> None: ...
    def exists(self, key: str) -> bool: ...
    def local_path(self, key: str) -> Path | None: ...
    def iter_bytes(self, key: str) -> Iterator[bytes]: ...
    def download(self, key: str, dest: Path) -> bool: ...
    def ping(self) -> None: ...


class LocalObjectStore:
    kind = "local"

    def __init__(self, root: Path | Callable[[], Path]):
        self._root = root if callable(root) else (lambda: root)

    @property
    def root(self) -> Path:
        return Path(self._root())

    def _path(self, key: str) -> Path:
        run_id, _, name = key.partition("/")
        key_for(run_id, name)  # validates
        return self.root / run_id / name

    def run_dir(self, run_id: str) -> Path:
        return self.root / run_id

    def put_file(self, key: str, path: Path) -> None:
        dest = self._path(key)
        if dest.resolve() == path.resolve():
            return  # pipeline wrote straight into the run folder
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)

    def put_bytes(self, key: str, data: bytes) -> None:
        dest = self._path(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def local_path(self, key: str) -> Path | None:
        p = self._path(key)
        return p if p.is_file() else None

    def iter_bytes(self, key: str) -> Iterator[bytes]:
        with self._path(key).open("rb") as f:
            yield from iter(lambda: f.read(1 << 16), b"")

    def download(self, key: str, dest: Path) -> bool:
        p = self.local_path(key)
        if not p:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        if p.resolve() != dest.resolve():
            shutil.copyfile(p, dest)
        return True

    def ping(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)


class S3ObjectStore:
    """Any S3-compatible service (AWS S3, MinIO, R2...). Credentials come from the standard AWS chain
    (AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY env, instance role, ...); they are never logged."""

    kind = "s3"

    def __init__(
        self,
        bucket: str,
        endpoint_url: str | None = None,
        prefix: str = "runs/",
        region: str | None = None,
        client: Any = None,
    ):
        if not bucket:
            raise ValueError("OBJECT_STORE=s3 needs S3_BUCKET")
        self.bucket = bucket
        self.prefix = prefix if not prefix or prefix.endswith("/") else prefix + "/"
        if client is None:
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "s3",
                endpoint_url=endpoint_url,
                region_name=region,
                config=Config(signature_version="s3v4", retries={"max_attempts": 5, "mode": "standard"}),
            )
        self.client = client

    def _k(self, key: str) -> str:
        run_id, _, name = key.partition("/")
        return self.prefix + key_for(run_id, name)

    def put_file(self, key: str, path: Path) -> None:
        self.client.upload_file(str(path), self.bucket, self._k(key), ExtraArgs={"ContentType": content_type(key)})

    def put_bytes(self, key: str, data: bytes) -> None:
        self.client.put_object(Bucket=self.bucket, Key=self._k(key), Body=data, ContentType=content_type(key))

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=self._k(key))
            return True
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return False
            raise

    def local_path(self, key: str) -> Path | None:
        return None

    def iter_bytes(self, key: str) -> Iterator[bytes]:
        body = self.client.get_object(Bucket=self.bucket, Key=self._k(key))["Body"]
        try:
            yield from body.iter_chunks(1 << 16)
        finally:
            body.close()

    def download(self, key: str, dest: Path) -> bool:
        if not self.exists(key):
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        self.client.download_file(self.bucket, self._k(key), str(dest))
        return True

    def ping(self) -> None:
        self.client.head_bucket(Bucket=self.bucket)
