import json
import os
from collections import defaultdict
from typing import Dict

import allure
import pytest
from data_validation.standardized.tests.test_deposition import HelperTestDeposition

from common.fs import FileSystemApi


@pytest.mark.run
@pytest.mark.parametrize("dataset, run_name", pytest.cryoet.dataset_run_combinations, scope="session")
class TestRun:
    @allure.title("Run: sanity check run metadata.")
    def test_metadata(self, run_name: str, run_metadata: Dict):
        assert run_metadata["run_name"] == run_name
        if "last_updated_at" in run_metadata:
            assert isinstance(run_metadata["last_updated_at"], int)

    @allure.title("Run: valid corresponding deposition metadata.")
    def test_deposition_id(self, run_name, dataset_metadata: Dict, bucket: str, filesystem: FileSystemApi):
        # need run_name as parameter to prevent pytest error (expects run_name as a parametrized argument)
        del run_name
        # TODO: Change this to failing instead of skipping when all run_metadata.json has deposition id?
        if dataset_metadata["deposition_id"] is None:
            pytest.skip("No deposition_id for run found.")
        HelperTestDeposition.check_deposition_metadata(dataset_metadata["deposition_id"], bucket, filesystem)

    @allure.title("Run: at most one tilt series per deposition and frame subset.")
    def test_tiltseries_frame_subsets(self, run_dir: str, filesystem: FileSystemApi):
        dirs_by_key = defaultdict(list)
        for file in filesystem.glob(f"{run_dir}/TiltSeries/*/tiltseries_metadata.json"):
            with filesystem.open(file, "r") as f:
                metadata = json.load(f)
            key = (metadata.get("deposition_id"), metadata.get("frame_subset") or "full")
            dirs_by_key[key].append(os.path.basename(os.path.dirname(file)))
        duplicates = {key: dirs for key, dirs in dirs_by_key.items() if len(dirs) > 1}
        assert not duplicates, f"Several tilt series with the same (deposition_id, frame_subset): {duplicates}"
