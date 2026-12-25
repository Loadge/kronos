"""No e2e test is lost between the jobs of a pipeline, and none runs twice."""

import pytest

from tests.shares import my_share

ITEMS = [f"t{i}" for i in range(11)]


@pytest.mark.parametrize("total", [1, 2, 3, 12])
def test_every_test_runs_in_exactly_one_job(total):
    jobs = [
        my_share(ITEMS, {"CI_NODE_INDEX": str(i), "CI_NODE_TOTAL": str(total)})
        for i in range(1, total + 1)
    ]
    assert sorted(x for mine, _ in jobs for x in mine) == sorted(ITEMS)
    for mine, left in jobs:
        assert sorted(mine + left) == sorted(ITEMS)
    sizes = [len(mine) for mine, _ in jobs]
    assert max(sizes) - min(sizes) <= 1


@pytest.mark.parametrize(
    "env", [{}, {"CI_NODE_TOTAL": "1"}, {"CI_NODE_INDEX": "", "CI_NODE_TOTAL": ""}]
)
def test_a_run_that_is_not_split_has_them_all(env):
    """A job without `parallel` gets a total of 1, and no index."""
    assert my_share(ITEMS, env) == (ITEMS, [])
