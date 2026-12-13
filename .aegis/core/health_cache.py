"""Local, opt-in memoization of pure health signals, never checker outcomes."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import sys
from pathlib import Path

from .models import ProjectConfig
from .storage import atomic_write_text

_LOG = logging.getLogger(__name__)


def private_directory(directory: Path, project: Path) -> Path:
    """Reject repo-controlled keys. Parent permissions remain the operator's responsibility."""
    path = Path(directory).absolute()
    root = path.resolve()
    if path.is_symlink() or root.is_relative_to(project.resolve()):
        raise ValueError("cache must be a private directory outside the project")
    if root.exists():
        info = root.stat()
        if not root.is_dir() or (os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077)):
            raise ValueError("cache directory must be owner-only (0700)")
    return root


def _key(folder: Path) -> bytes:
    path = folder / ".aegis-health.key"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        if path.is_symlink() or not path.is_file():
            raise ValueError("invalid cache key")
        key = path.read_bytes()
        if len(key) != 32:
            raise ValueError("incomplete cache key")
        return key
    key = os.urandom(32)
    with os.fdopen(fd, "wb") as stream:
        stream.write(key)
    return key


def _mac(key: bytes, data: dict) -> str:
    body = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(key, body, hashlib.sha256).hexdigest()


class HealthCache:
    """One atomic snapshot per project. Same inputs produce interchangeable entries."""

    def __init__(self, config: ProjectConfig, directory: Path, analyzer_files: list[Path]):
        self.stats = {"hits": 0, "misses": 0, "removed": 0, "invalid": False}
        self.previous = {}
        self.entries = {}
        self.key = None
        root = config.project_root.resolve()
        try:
            folder = private_directory(directory, root)
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            folder = private_directory(folder, root)
            project = hashlib.sha256(f"{root}\0{config.project_id}".encode()).hexdigest()
            self.path = folder / f"health-{project}.json"
            signature = hashlib.sha256((project + sys.version).encode())
            for source in [config.config_file, Path(__file__), Path(__file__).with_name("health_scope.py"),
                           *analyzer_files]:
                signature.update(hashlib.sha256(source.read_bytes()).digest())
            self.signature = signature.hexdigest()
            self.key = _key(folder)
            self._load()
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            _LOG.warning("Health cache unavailable (%s), analyzing all files", type(exc).__name__)
            self.stats["invalid"] = True

    def _load(self) -> None:
        if self.path.is_symlink():
            self.key = None
            raise ValueError("redirected cache record")
        if not self.path.exists():
            return
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("invalid cache")
        mac = data.pop("mac")
        if not hmac.compare_digest(mac, _mac(self.key, data)):
            raise ValueError("cache digest mismatch")
        if data["signature"] == self.signature:
            self.previous = data["entries"]

    def analyze(self, analyzer, file: Path, root: Path, adapters: list) -> dict:
        rel = file.resolve().relative_to(root).as_posix()
        content = file.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        entry = self.previous.get(rel)
        if entry and entry["digest"] == digest and entry["analyzer"] == analyzer.analyzer_id:
            self.stats["hits"] += 1
        else:
            self.stats["misses"] += 1
            # Analyze exactly the bytes hashed, including during concurrent edits.
            result = analyzer.analyze(str(file), root, adapters, content=content)
            entry = {"analyzer": analyzer.analyzer_id, "digest": digest, "result": result}
        self.entries[rel] = entry
        return entry["result"]

    def save(self) -> dict:
        self.stats["removed"] = len(self.previous.keys() - self.entries.keys())
        if self.key and self.entries != self.previous:
            data = {"signature": self.signature, "entries": self.entries}
            data["mac"] = _mac(self.key, data)
            try:
                atomic_write_text(self.path, json.dumps(data, ensure_ascii=False))
            except OSError as exc:
                _LOG.warning("Health cache write failed (%s), keeping fresh analysis", type(exc).__name__)
                self.stats["invalid"] = True
        return self.stats
