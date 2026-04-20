"""Dependency vulnerability checker using the OSV (Open Source Vulnerabilities) API."""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List

import requests


@dataclass
class DepVuln:
    package: str
    version: str
    vuln_id: str
    severity: str
    title: str
    description: str
    fixed_in: List[str] = field(default_factory=list)
    references: List[str] = field(default_factory=list)


class DependencyChecker:
    OSV_URL = "https://api.osv.dev/v1/query"

    def check_repo(self, source) -> List[DepVuln]:
        """Parse dependency files from *source* and query OSV for CVEs."""
        packages = self._parse_all(source)
        vulns: List[DepVuln] = []
        for name, (version, ecosystem) in packages.items():
            vulns += self._query(name, version, ecosystem)
        return vulns

    # ------------------------------------------------------------------
    # Dependency file parsers
    # ------------------------------------------------------------------

    def _parse_all(self, source) -> Dict[str, tuple]:
        """Returns {package_name: (version, ecosystem)}."""
        pkgs: Dict[str, tuple] = {}

        for _, content in source.find_by_name("requirements*.txt"):
            self._parse_requirements_txt_content(content, pkgs)

        for _, content in source.find_by_name("pyproject.toml"):
            self._parse_pyproject_content(content, pkgs)

        for _, content in source.find_by_name("setup.cfg"):
            self._parse_setup_cfg_content(content, pkgs)

        for rel, content in source.find_by_name("package.json"):
            if "node_modules" not in rel:
                self._parse_package_json_content(content, pkgs)

        return pkgs

    def _parse_requirements_txt_content(self, content: str, pkgs: dict) -> None:
        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith(("#", "-", "http")):
                continue
            m = re.match(r"([A-Za-z0-9_.\-]+)\s*(?:==|>=|<=|~=|!=)\s*([^\s,;#]+)", line)
            if m:
                pkgs[m.group(1).lower()] = (m.group(2), "PyPI")

    def _parse_pyproject_content(self, content: str, pkgs: dict) -> None:
        try:
            try:
                import tomllib
            except ImportError:
                import tomli as tomllib  # type: ignore[no-redef]
            data = tomllib.loads(content)
            for dep in data.get("project", {}).get("dependencies", []):
                m = re.match(r"([A-Za-z0-9_.\-]+)\s*(?:==|>=|<=|~=)?\s*([^\s,;#]*)", dep)
                if m:
                    pkgs[m.group(1).lower()] = (m.group(2) or "unknown", "PyPI")
        except Exception:
            pass

    def _parse_setup_cfg_content(self, content: str, pkgs: dict) -> None:
        in_requires = False
        for line in content.splitlines():
            if "install_requires" in line:
                in_requires = True
                continue
            if in_requires:
                if line.startswith(("[", "\t", " ")):
                    line = line.strip()
                    if not line or line.startswith("["):
                        in_requires = False
                        continue
                    m = re.match(r"([A-Za-z0-9_.\-]+)\s*(?:==|>=|<=|~=)?\s*([^\s,;#]*)", line)
                    if m:
                        pkgs[m.group(1).lower()] = (m.group(2) or "unknown", "PyPI")
                else:
                    in_requires = False

    def _parse_package_json_content(self, content: str, pkgs: dict) -> None:
        try:
            data = json.loads(content)
            all_deps: dict = {}
            all_deps.update(data.get("dependencies", {}))
            all_deps.update(data.get("devDependencies", {}))
            for name, ver in all_deps.items():
                pkgs[name.lower()] = (ver.lstrip("^~>=<"), "npm")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # OSV API
    # ------------------------------------------------------------------

    def _query(self, package: str, version: str, ecosystem: str) -> List[DepVuln]:
        try:
            payload = {
                "version": version,
                "package": {"name": package, "ecosystem": ecosystem},
            }
            resp = requests.post(self.OSV_URL, json=payload, timeout=10)
            if resp.status_code != 200:
                return []
            data = resp.json()
            results = []
            for v in data.get("vulns", []):
                results.append(DepVuln(
                    package=package,
                    version=version,
                    vuln_id=v.get("id", ""),
                    severity=self._severity(v),
                    title=v.get("summary", "")[:120],
                    description=v.get("details", "")[:400],
                    fixed_in=self._fixed_versions(v),
                    references=[r.get("url", "") for r in v.get("references", [])[:3]],
                ))
            return results
        except Exception:
            return []

    @staticmethod
    def _severity(vuln: dict) -> str:
        for entry in vuln.get("severity", []):
            score_str = entry.get("score", "")
            # CVSS v3 vector strings contain "AV:" — extract base score from "CVSS:3.x/…"
            # The OSV score field may be the vector string itself.
            try:
                # Try to find a numeric score
                nums = re.findall(r"\d+\.\d+", score_str)
                if nums:
                    s = float(nums[0])
                    if s >= 9.0:
                        return "CRITICAL"
                    if s >= 7.0:
                        return "HIGH"
                    if s >= 4.0:
                        return "MEDIUM"
                    return "LOW"
            except Exception:
                pass
        return "UNKNOWN"

    @staticmethod
    def _fixed_versions(vuln: dict) -> List[str]:
        fixed = []
        for affected in vuln.get("affected", []):
            for rng in affected.get("ranges", []):
                for event in rng.get("events", []):
                    if "fixed" in event:
                        fixed.append(event["fixed"])
        return fixed
