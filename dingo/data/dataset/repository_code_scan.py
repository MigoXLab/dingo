"""Batch scanner staging owned by repository-code datasets."""

import itertools
from collections.abc import Generator

from dingo.io import Data


class RepositoryCodeScanMixin:
    def get_data(self):
        batch_size = self.input_args.executor.batch_size
        if batch_size < 1:
            raise ValueError("repository scan batch_size must be positive")
        source_iter = iter(self._ds)
        while raw_batch := list(itertools.islice(source_iter, batch_size)):
            records = []
            for raw in raw_batch:
                converted = self.converter(raw)
                if isinstance(converted, Generator):
                    records.extend(converted)
                else:
                    records.append(converted)
            self._scan_batch(records)
            yield from records

    def _scan_batch(self, records: list[Data]) -> None:
        from dingo.model.rule.repository_code_quality.rules.clamav_scan import ClamAVBatchScanner
        from dingo.model.rule.repository_code_quality.rules.gitleaks_scan import GitleaksBatchScanner

        settings = {}
        for evaluator in self.input_args.evaluator:
            for item in evaluator.evals:
                if item.name not in {"RuleRepositoryCodeValidator", "LLMRepositoryCodeQualityPipeline",
                                     "LLMRepositoryCodeValidatorPipeline"}:
                    continue
                config = item.config
                for name in ("clamav", "gitleaks"):
                    enabled = getattr(config, f"{name}_enabled", item.name in {
                        "LLMRepositoryCodeQualityPipeline", "LLMRepositoryCodeValidatorPipeline"})
                    if not enabled:
                        continue
                    timeout = getattr(config, f"{name}_timeout", 600 if name == "clamav" else 300)
                    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
                        raise ValueError(f"{name}_timeout must be a positive integer")
                    executable = getattr(config, f"{name}_executable", "clamscan" if name == "clamav" else "gitleaks")
                    settings.setdefault((name, executable, timeout), []).append(item.name)
        if not settings:
            return

        contents = [record.content.encode("utf-8", errors="replace")
                    if isinstance(getattr(record, "content", None), str) else None for record in records]
        names = []
        for record in records:
            file_meta = getattr(record, "file_meta", None)
            names.append(getattr(record, "file_name", None) or
                         (file_meta.get("file_name") if isinstance(file_meta, dict) else None))
        for (name, executable, timeout), metrics in settings.items():
            # 前置探测（fail-fast）：扫描器启用但不可用直接报错，
            # 不产出整批 error 状态的覆盖标签。capability 结果每进程缓存。
            from dingo.model.rule.repository_code_quality.rule_code_validator import ensure_scanner_available

            ensure_scanner_available(name, executable)
            scanner_type = ClamAVBatchScanner if name == "clamav" else GitleaksBatchScanner
            results = scanner_type(executable=executable, timeout=timeout).scan_many(contents, names)
            if len(results) != len(records):
                raise RuntimeError(f"{name} returned {len(results)} results for {len(records)} records")
            for record, result in zip(records, results):
                scanned = {
                    "status": result.status,
                    "signature": getattr(result, "signature", None),
                    "rules": getattr(result, "rules", ()),
                    "reason": result.reason,
                }
                all_results = getattr(record, "repository_scan_results", None)
                if not isinstance(all_results, dict):
                    all_results = {}
                    setattr(record, "repository_scan_results", all_results)
                    record._derived_fields.add("repository_scan_results")
                for metric in metrics:
                    all_results.setdefault(metric, {})[name] = scanned
