"""Pin the runtime dependency closure of talent-market-scout from the installed venv.

Usage: python scripts/export_requirements.py > requirements.txt
"""
import re
from importlib import metadata

from packaging.markers import default_environment
from packaging.requirements import Requirement

ROOT = "talent-market-scout"
env = default_environment()
# Pin for Streamlit Community Cloud (Linux), so evaluate markers for linux too.
envs = [env, dict(env, sys_platform="linux", platform_system="Linux", os_name="posix")]
seen: dict[str, str] = {}
stack = [ROOT]
while stack:
    name = stack.pop()
    key = re.sub(r"[-_.]+", "-", name).lower()
    if key in seen:
        continue
    try:
        dist = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        seen[key] = ""  # not installed here (e.g. a linux-only marker): leave it to pip
        continue
    seen[key] = dist.version
    for r in dist.requires or []:
        req = Requirement(r)
        if req.marker and not any(req.marker.evaluate(dict(e, extra="")) for e in envs):
            continue
        stack.append(req.name)
seen.pop(re.sub(r"[-_.]+", "-", ROOT).lower())
print("# Runtime dependencies for Streamlit Community Cloud, pinned from the tested development venv")
print("# (Python 3.12). Development tools (pytest, ruff, respx) are in pyproject's [dev] extra.")
print("# Regenerate after changing dependencies: python scripts/export_requirements.py > requirements.txt")
for k in sorted(seen):
    print(f"{k}=={seen[k]}" if seen[k] else f"# {k} (platform-specific, resolved by pip)")
