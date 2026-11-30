"""Batch ClamAV scans of delivered record content, without executing it.

One clamscan process handles a bounded batch so the signature database is not
loaded once per record. Every staged file must produce its own scan result;
missing output and scanner errors never become a clean result.
"""

from __future__ import annotations
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class ScanResult:
    status: str  # clean | hit | error | skipped
    signature: str | None = None
    reason: str | None = None


class ClamAVBatchScanner:
    def __init__(self, executable: str = "clamscan", timeout: int = 600):
        self.executable = shutil.which(executable)
        self.timeout = timeout

    def capability(self) -> dict[str, str]:
        if not self.executable:
            return {"status": "unavailable", "reason": "clamscan executable missing"}
        try:
            result = subprocess.run(
                [self.executable, "--version"], capture_output=True, text=True,
                timeout=10, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"status": "unavailable", "reason": f"{type(exc).__name__}: {exc}"}
        if result.returncode:
            return {"status": "unavailable", "reason": result.stderr.strip()[:200]}
        probe = self.scan_many([b"dingo-repository ClamAV preflight"])[0]
        if probe.status != "clean":
            return {"status": "unavailable", "reason": probe.reason or probe.signature or probe.status,
                    "version": result.stdout.strip()[:200]}
        return {"status": "available", "version": result.stdout.strip()[:200]}

    def scan_many(self, contents: Sequence[bytes | None],
                  file_names: Sequence[str | None] | None = None) -> list[ScanResult]:
        results = [ScanResult("skipped", reason="content absent") for _ in contents]
        indexes = [i for i, content in enumerate(contents) if content]
        if not indexes:
            return results
        if not self.executable:
            for i in indexes:
                results[i] = ScanResult("error", reason="clamscan executable missing")
            return results
        with tempfile.TemporaryDirectory(prefix="dingo-repository-clamav-") as tmp:
            paths = []
            for i in indexes:
                suffix = Path(file_names[i] or "").suffix.lower() if file_names else ""
                if not re.fullmatch(r"\.[a-z0-9]{1,12}", suffix):
                    suffix = ".bin"
                path = Path(tmp) / f"record-{i:06d}{suffix}"
                path.write_bytes(contents[i])  # type: ignore[arg-type]
                paths.append(path)
            try:
                proc = subprocess.run(
                    [self.executable, "--no-summary", "--stdout",
                     "--fail-if-cvd-older-than=30", *map(str, paths)],
                    capture_output=True, text=True, timeout=self.timeout,
                    check=False, errors="replace",
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                for i in indexes:
                    results[i] = ScanResult("error", reason=f"{type(exc).__name__}: {exc}"[:200])
                return results
            lines = proc.stdout.splitlines()
            for i, path in zip(indexes, paths):
                prefix = f"{path}: "
                matching = [line[len(prefix):] for line in lines if line.startswith(prefix)]
                if len(matching) != 1:
                    results[i] = ScanResult("error", reason="ClamAV result missing or ambiguous")
                    continue
                result = matching[0]
                if result == "OK":
                    results[i] = ScanResult("clean")
                elif result.endswith(" FOUND"):
                    signature = result[:-6]
                    if re.fullmatch(r"[\w. +:/-]{1,180}", signature):
                        results[i] = ScanResult("hit", signature=signature)
                    else:
                        results[i] = ScanResult("error", reason="invalid signature name")
                else:
                    results[i] = ScanResult("error", reason=result[:200])
            if proc.returncode not in (0, 1):
                # ClamAV may have reported OK for some files before a batch
                # error. Keep those per-file results; missing files stay error.
                for i in indexes:
                    if results[i].status == "skipped":
                        results[i] = ScanResult("error", reason=f"clamscan exit {proc.returncode}")
        return results
