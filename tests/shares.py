"""The e2e suite split between the jobs of a pipeline (`parallel: N` in .gitlab-ci.yml).

Playwright's driver loses about 4 MB per test that keeps a trace and gives none back until it
ends: the whole suite in one job filled the 8 GB of a runner.
"""

from __future__ import annotations


def my_share(items: list, env: dict) -> tuple[list, list]:
    """The items this job runs and those it leaves to the others. All, outside such a job."""
    index, total = int(env.get("CI_NODE_INDEX") or 1), int(env.get("CI_NODE_TOTAL") or 1)
    mine = [x for i, x in enumerate(items) if i % total == index - 1]
    return mine, [x for i, x in enumerate(items) if i % total != index - 1]
