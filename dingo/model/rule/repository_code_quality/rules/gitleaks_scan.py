"""Batch Gitleaks scan of delivered record content.

Only rule identifiers and scan statuses leave this module. Matched secret text
is redacted in Gitleaks' temporary report and never copied to QC artifacts.
"""

from __future__ import annotations
import json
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
    rules: tuple[str, ...] = ()
    reason: str | None = None


class GitleaksBatchScanner:
    def __init__(self, executable: str = "gitleaks", timeout: int = 300,
                 config: str | None = None):
        self.executable = shutil.which(executable)
        self.timeout = timeout
        self.config = config

    def capability(self) -> dict[str, str]:
        if not self.executable:
            return {"status": "unavailable", "reason": "gitleaks executable missing"}
        try:
            proc = subprocess.run([self.executable, "version"], capture_output=True,
                                  text=True, timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"status": "unavailable", "reason": f"{type(exc).__name__}: {exc}"[:200]}
        if proc.returncode:
            return {"status": "unavailable", "reason": proc.stderr.strip()[:200]}
        probe = self.scan_many([b"dingo-repository gitleaks preflight"])[0]
        if probe.status != "clean":
            return {"status": "unavailable", "reason": probe.reason or probe.status,
                    "version": proc.stdout.strip()[:100]}
        return {"status": "available", "version": proc.stdout.strip()[:100]}

    def scan_many(self, contents: Sequence[bytes | None],
                  file_names: Sequence[str | None] | None = None) -> list[ScanResult]:
        results = [ScanResult("skipped", reason="content absent") for _ in contents]
        indexes = [i for i, content in enumerate(contents) if content]
        if not indexes:
            return results
        if not self.executable:
            for i in indexes:
                results[i] = ScanResult("error", reason="gitleaks executable missing")
            return results
        with tempfile.TemporaryDirectory(prefix="dingo-repository-gitleaks-") as tmp:
            root = Path(tmp)
            source = root / "input"
            source.mkdir()
            paths = {}
            for i in indexes:
                suffix = Path(file_names[i] or "").suffix.lower() if file_names else ""
                if not re.fullmatch(r"\.[a-z0-9]{1,12}", suffix):
                    suffix = ".txt"
                path = source / f"record-{i:06d}{suffix}"
                path.write_bytes(contents[i])  # type: ignore[arg-type]
                paths[str(path)] = i
            report_path = root / "findings.json"
            cmd = [self.executable, "dir", "--no-banner", "--log-level", "error",
                   "--redact=100", "--report-format", "json", "--report-path",
                   str(report_path)]
            if self.config:
                cmd += ["--config", self.config]
            cmd.append(str(source))
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True,
                                      timeout=self.timeout, check=False, errors="replace")
            except (OSError, subprocess.TimeoutExpired) as exc:
                for i in indexes:
                    results[i] = ScanResult("error", reason=f"{type(exc).__name__}: {exc}"[:200])
                return results
            if proc.returncode not in (0, 1) or not report_path.is_file():
                reason = f"gitleaks exit {proc.returncode}; {proc.stderr.strip()[:120]}"[:200]
                for i in indexes:
                    results[i] = ScanResult("error", reason=reason)
                return results
            try:
                findings = json.loads(report_path.read_text(encoding="utf-8"))
                if not isinstance(findings, list):
                    raise ValueError("Gitleaks report is not an array")
                rules_by_index: dict[int, set[str]] = {}
                for finding in findings:
                    if not isinstance(finding, dict):
                        raise ValueError("invalid Gitleaks finding")
                    file_path = str(finding.get("File") or "")
                    rule = str(finding.get("RuleID") or "")
                    if file_path not in paths or not re.fullmatch(r"[\w.:-]{1,120}", rule):
                        raise ValueError("unmapped Gitleaks finding")
                    rules_by_index.setdefault(paths[file_path], set()).add(rule)
                if proc.returncode == 1 and not findings:
                    raise ValueError("Gitleaks exit 1 without findings")
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
                for i in indexes:
                    results[i] = ScanResult("error", reason=f"{type(exc).__name__}: {exc}"[:200])
                return results
            for i in indexes:
                rules = tuple(sorted(rules_by_index.get(i, ())))
                results[i] = ScanResult("hit", rules=rules) if rules else ScanResult("clean")
        return results
