from collections import defaultdict

import pytest


def test_runs_exist():
    assert len(pytest.cryoet.runs) != 0, "No runs found"


@pytest.mark.parametrize(
    "run",
    pytest.cryoet.runs,
    ids=[run.name for run in pytest.cryoet.runs],
    scope="session",
)
def test_tiltseries_per_run_are_distinct(run):
    """
    A run can have several tilt series, one per frame subset (e.g. the full tilt series and its even frame-sum version).
    The curator labels each tilt series entry of the config with frame_subset (absent means full).
    """
    tiltseries = [ts for ts in pytest.cryoet.tiltseries if ts.get_run().name == run.name]
    names_by_subset = defaultdict(list)
    for ts in tiltseries:
        names_by_subset[ts.get_frame_subset()].append(ts.name)
    duplicates = {subset: names for subset, names in names_by_subset.items() if len(names) > 1}
    assert not duplicates, (
        f"Run '{run.name}' resolves to several tiltseries with the same frame_subset: {duplicates}. A run may have at "
        "most one tiltseries per frame_subset (full, even, odd). Label each tiltseries entry with frame_subset, route "
        "run subgroups to a single tiltseries source with complementary parent_filters, or pick one stack (prefer the "
        "raw/unaligned form)."
    )
    identifiers = [ts.identifier for ts in tiltseries]
    assert len(set(identifiers)) == len(identifiers), f"Run '{run.name}' has duplicate tiltseries ids: {identifiers}"
