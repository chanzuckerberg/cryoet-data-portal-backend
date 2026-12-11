import json
import re
from typing import Dict, List

import allure
import numpy as np
import pandas as pd
import pytest
from data_validation.shared.helper.tiltseries_helper import (
    TILT_AXIS_ANGLE_REGEX,
    angular_difference,
    assert_angle_in_valid_range,
)

from common.fs import FileSystemApi


def matrix_to_angle(matrix: list[list[float]]) -> float:
    """
    Converts a 2x2 rotation matrix into an angle in degrees.

    Args:
        matrix: A 2x2 list of floats representing the rotation matrix.

    Returns:
        The rotation angle in degrees.
    """
    # Extract the elements of the matrix
    r00, r01 = matrix[0]
    r10, r11 = matrix[1]

    # Calculate the angle in radians using atan2
    angle_radians = np.arctan2(r10, r00)

    # Convert the angle to degrees
    angle_degrees = np.rad2deg(angle_radians)

    return angle_degrees


@pytest.mark.alignment
@pytest.mark.parametrize("dataset, run_name, aln_dir", pytest.cryoet.dataset_run_alignment_combinations, scope="session")
class TestAlignments:
    """
    A class to test alignment tilt angle data. Only checking that the # of angles in these files are consistent with other files /
    data and that they properly map to other files / data. Other data validation tests is done in respective classes.
    Spans .tlt, .rawtlt, .mdoc, tiltseries_metadata.json, frames files.
    Ordering:
        - .tlt (<=) maps to .rawtlt (not necessarily 1:1)
        - .rawtlt (<=) maps to .mdoc (not necessarily 1:1)
        - .mdoc (==) one-to-one with frames files & tiltseries_metadata size["z"]
        - tiltseries metadata size["z"] == frames_count == # of frames files

    Extra test redundancy is added for the cases where files sometimes do not exist.
    Extra redundancy tests are done on the tiltseries metadata size["z"] since frames_count / # of frames files may be 0
        when no frames are present and that is a valid case. To ensure consistency, we rely on the check
        tiltseries metadata size["z"] == frames_count == # of frames files.
    """

    @pytest.fixture
    def alignment_tiltseries_metadata_range(self, alignment_tiltseries_metadata: Dict) -> List[float]:
        # add tilt_step to max because arange is end value exclusive
        return np.arange(
            alignment_tiltseries_metadata["tilt_range"]["min"],
            alignment_tiltseries_metadata["tilt_range"]["max"] + alignment_tiltseries_metadata["tilt_step"],
            alignment_tiltseries_metadata["tilt_step"],
        ).tolist()

    @pytest.fixture
    def mdoc_tilt_axis_angle(self, mdoc_data: pd.DataFrame) -> float:
        # To convert the data from the mdoc into a data frame, all the global records are added to each section's data
        titles = mdoc_data["titles"][0]
        for title in titles:
            if result := re.match(TILT_AXIS_ANGLE_REGEX, title.lower()):
                return float(result[1])
        pytest.fail("No Tilt axis angle found")

    ### BEGIN Tilt .tlt tests ###
    @allure.title("Alignment: angles exist.")
    def test_tilt_count(self, alignment_tilt: pd.DataFrame):
        assert len(alignment_tilt) > 0

    @allure.title("Alignment: angles are within the expected range [-90, 90].")
    def test_tilt_angle_range(self, alignment_tilt: pd.DataFrame):
        assert all(-90 <= angle <= 90 for angle in alignment_tilt["TiltAngle"])

    @allure.title("Alignment: number of tilt angles equals the number of raw tilt angles.")
    def test_tilt_raw_tilt(self, alignment_tilt: pd.DataFrame, alignment_tiltseries_raw_tilt: pd.DataFrame):
        assert len(alignment_tilt) == len(alignment_tiltseries_raw_tilt), (
            f"Tilt file has {len(alignment_tilt)} angles, but raw tilt file has {len(alignment_tiltseries_raw_tilt)} angles."
        )

    @allure.title("Alignment: number of tilt angles is less than or equal to the number of mdoc tilt angles.")
    def test_tilt_mdoc(self, alignment_tilt: pd.DataFrame, mdoc_data: pd.DataFrame):
        assert len(alignment_tilt) <= len(mdoc_data), (
            f"Tilt file has {len(alignment_tilt)} angles, but mdoc file has {len(mdoc_data)} angles."
        )

    @allure.title(
        "Alignment: number of tilt angles is less than or equal to the number of tiltseries metadata size['z'].",
    )
    def test_tilt_tiltseries_metadata(self, alignment_tilt: pd.DataFrame, alignment_tiltseries_metadata: Dict):
        assert len(alignment_tilt) <= alignment_tiltseries_metadata["size"]["z"]

    @allure.title("Alignment: tilt angle in mdoc file matches that in the alignment metadata [per_section_alignment_parameters.in_plane_rotation] (+/- 10 deg)")
    def test_mdoc_tilt_axis_angle_in_alignment_per_section_alignment_parameters(self, mdoc_tilt_axis_angle: float, alignment_metadata: dict[str, dict]):
        per_section_alignment_parameters = alignment_metadata.get("per_section_alignment_parameters")
        if not per_section_alignment_parameters:
            pytest.skip("Alignment metadata missing per_section_alignment_parameters.")
        # convert all in_plane_rotation matrices to angles and check against mdoc_tilt_axis_angle.
        # Angles wrap around 360 (e.g. mdoc -184 deg == in_plane 175 deg), so compare circularly.
        in_plane_rotations = [matrix_to_angle(psap["in_plane_rotation"]) for psap in per_section_alignment_parameters]
        assert_angle_in_valid_range(mdoc_tilt_axis_angle, "Mdoc tilt axis angle")
        for in_plane_rotation in in_plane_rotations:
            assert_angle_in_valid_range(in_plane_rotation, "Alignment in_plane_rotation angle")
        assert all(angular_difference(in_plane_rotation, mdoc_tilt_axis_angle) <= 10 for in_plane_rotation in in_plane_rotations), f"Mdoc tilt axis angle {mdoc_tilt_axis_angle} does not match all alignment metadata in_plane_rotation angles within +/- 10 degrees: {in_plane_rotations}"

    @allure.title("Alignment: refers to the full tilt series of its deposition, if the run has one.")
    def test_tiltseries_is_full(self, alignment_tiltseries_metadata: Dict, run_dir: str, filesystem: FileSystemApi):
        if (alignment_tiltseries_metadata.get("frame_subset") or "full") == "full":
            return
        deposition_id = alignment_tiltseries_metadata.get("deposition_id")
        for file in filesystem.glob(f"{run_dir}/TiltSeries/*/tiltseries_metadata.json"):
            with filesystem.open(file, "r") as f:
                metadata = json.load(f)
            if metadata.get("deposition_id") == deposition_id and (metadata.get("frame_subset") or "full") == "full":
                pytest.fail(
                    f"Alignment refers to a {alignment_tiltseries_metadata['frame_subset']} tilt series, but the full "
                    f"tilt series {file} exists.",
                )

    ### END Tiltseries consistency tests ###
