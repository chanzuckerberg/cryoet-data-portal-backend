from copy import deepcopy
from types import SimpleNamespace

import pytest
from importers.base_importer import BaseImporter
from importers.collection_metadata import CollectionMetadataImporter
from importers.ctf import CtfImporter
from importers.rawtilt import RawTiltImporter
from importers.tiltseries import PerSectionParameterGenerator, TiltSeriesImporter
from mypy_boto3_s3 import S3Client

from common.config import DepositionImportConfig
from common.fs import FileSystemApi
from tests.s3_import.util import create_config, create_config_with_mdoc, get_run_and_parents


def expected_psp_output(has_ctf: bool) -> list[dict]:
    expected_values = [
        (3, -4.38, 72249.28, 71262.08, -42.32, 0.0000, 0.1138, 28.4226),
        (2, -1.98, 72222.11, 71235.27, -50.87, 0.0000, 0.1169, 28.4226),
        (0, -0.00499939, 71568.57, 70590.66, -42.32, 0.0000, 0.1612, 27.7120),
        (1, 2.013, None, None, None, None, None, None),
    ]
    return [
        {
            "z_index": i,
            "frame_acquisition_order": entry[0],
            "raw_angle": entry[1],
            "major_defocus": entry[2] if has_ctf else None,
            "minor_defocus": entry[3] if has_ctf else None,
            "astigmatic_angle": entry[4] if has_ctf else None,
            "phase_shift": entry[5] if has_ctf else None,
            "cross_correlation": entry[6] if has_ctf else None,
            "max_resolution": entry[7] if has_ctf else None,
        }
        for i, entry in enumerate(expected_values)
    ]


def get_parents(config: DepositionImportConfig) -> dict[str, BaseImporter]:
    parents = get_run_and_parents(config)
    parents["tiltseries"] = next(TiltSeriesImporter.finder(config, **parents))
    return parents


def setup_psp_generator(config: DepositionImportConfig, parents: dict[str, BaseImporter]) -> None:
    for mdoc_importer in CollectionMetadataImporter.finder(config, **parents):
        mdoc_importer.import_item()

    for raw_tlt_importer in RawTiltImporter.finder(config, **parents):
        raw_tlt_importer.import_item()

    for ctf_importer in CtfImporter.finder(config, **parents):
        ctf_importer.import_item()


def test_psp_success(s3_fs: FileSystemApi, test_output_bucket: str, s3_client: S3Client) -> None:
    config = create_config(s3_fs, test_output_bucket)
    parents = get_parents(config)
    setup_psp_generator(config, parents)

    psp_generator = PerSectionParameterGenerator(config, parents)
    ds_name = parents["dataset"].name
    run_name = parents["run"].name
    assert f"{ds_name}/{run_name}/TiltSeries/100/TS_run1.rawtlt" == psp_generator.get_raw_tlt_path()
    assert f"{ds_name}/{run_name}/TiltSeries/100/TS_run1_CTFFIND_ctf.txt" == psp_generator.get_ctf_path()
    actual = psp_generator.get_data()
    expected_output = expected_psp_output(True)
    assert len(actual) == len(expected_output)
    assert actual == expected_output


def test_psp_close_tilt_angles(s3_fs: FileSystemApi, test_output_bucket: str, s3_client: S3Client) -> None:
    """
    Test the PerSectionParameterGenerator with a configuration that uses tilt angles that are within 0.1 degrees of each other,
    an uncommon case that should still be handled correctly.
    """
    config = create_config(s3_fs, test_output_bucket, "tiltseries/close_tilt_angles_mdoc_rawtlt.yaml")
    parents = get_parents(config)
    setup_psp_generator(config, parents)

    psp_generator = PerSectionParameterGenerator(config, parents)
    actual = psp_generator.get_data()
    expected_raw_angles = [-6.016, -5.9944, -4.38, -1.98, 2.013, 4.28, 6.0833, 6.09]
    expected_raw_angles.sort()
    actual_raw_angles = [entry["raw_angle"] for entry in actual]
    actual_raw_angles.sort()
    assert actual_raw_angles == expected_raw_angles


def test_psp_no_mdoc(s3_fs: FileSystemApi, test_output_bucket: str, s3_client: S3Client) -> None:
    config = create_config(s3_fs, test_output_bucket)
    parents = get_parents(config)
    config.object_configs.pop("collection_metadata")
    setup_psp_generator(config, parents)

    with pytest.raises(FileNotFoundError):
        psp_generator = PerSectionParameterGenerator(config, parents)
        psp_generator.get_data()


def test_psp_no_rawtilt(s3_fs: FileSystemApi, test_output_bucket: str, s3_client: S3Client) -> None:
    config = create_config(s3_fs, test_output_bucket)
    parents = get_parents(config)
    config.object_configs.pop("rawtilt")
    setup_psp_generator(config, parents)

    with pytest.raises(FileNotFoundError):
        PerSectionParameterGenerator(config, parents)


def test_psp_mdoc_rawtlt_mismatch(s3_fs: FileSystemApi, test_output_bucket: str, s3_client: S3Client) -> None:
    config = create_config(s3_fs, test_output_bucket, "tiltseries/invalid_mdoc_rawtlt.yaml")
    parents = get_parents(config)
    setup_psp_generator(config, parents)

    psp_generator = PerSectionParameterGenerator(config, parents)

    with pytest.raises(KeyError):
        psp_generator.get_data()


@pytest.mark.parametrize(
    "excluded_sections, run_data, expected_z_indices",
    [
        ("5", None, [0, 1, 2, 3]),  # the raw angle 6 has no mdoc entry
        ("{excluded_sections}", {"excluded_sections": "5"}, [0, 1, 2, 3]),  # from the run data map
        ("2,5", None, [0, 2, 3]),
    ],
)
def test_psp_excluded_sections(
    s3_fs: FileSystemApi,
    test_output_bucket: str,
    s3_client: S3Client,
    excluded_sections: str,
    run_data: dict | None,
    expected_z_indices: list[int],
) -> None:
    """Sections listed in the tilt series' excluded_sections get no per-section parameters (and need no mdoc entry)."""
    config = create_config(s3_fs, test_output_bucket, "tiltseries/invalid_mdoc_rawtlt.yaml")
    tiltseries_config = deepcopy(config.get_object_configs("tiltseries"))
    tiltseries_config[0]["excluded_sections"] = excluded_sections
    config._set_object_configs("tiltseries", tiltseries_config)
    if run_data is not None:
        run_name = get_run_and_parents(config)["run"].name
        config.run_data_map = {run_name: run_data}
    parents = get_parents(config)
    setup_psp_generator(config, parents)

    actual = PerSectionParameterGenerator(config, parents).get_data()
    assert [entry["z_index"] for entry in actual] == expected_z_indices


def test_psp_no_ctf(
    s3_fs: FileSystemApi,
    test_output_bucket: str,
    s3_client: S3Client,
) -> None:
    config = create_config(s3_fs, test_output_bucket)
    parents = get_parents(config)
    config.object_configs.pop("ctf")
    setup_psp_generator(config, parents)

    psp_generator = PerSectionParameterGenerator(config, parents)
    actual = psp_generator.get_data()

    ds_name = parents["dataset"].name
    run_name = parents["run"].name
    assert f"{ds_name}/{run_name}/TiltSeries/100/TS_run1.rawtlt" == psp_generator.get_raw_tlt_path()
    assert psp_generator.get_ctf_path() is None
    expected_output = expected_psp_output(False)
    assert len(actual) == len(expected_output)
    assert actual == expected_output


def test_psp_acquisition_order_from_datetime(s3_fs: FileSystemApi, test_output_bucket: str) -> None:
    """With acquisition_order_from_datetime, an angle-sorted mdoc (ZValue = angle rank) gives the time-rank
    frame_acquisition_order, i.e. the same per-section parameters as the time-ordered mdoc."""
    config = create_config_with_mdoc(
        s3_fs,
        test_output_bucket,
        "anglesorted",
        {"acquisition_order_from_datetime": True},
    )
    parents = get_parents(config)
    setup_psp_generator(config, parents)

    actual = PerSectionParameterGenerator(config, parents).get_data()
    assert actual == expected_psp_output(True)


def test_psp_angle_sorted_mdoc_defaults_to_zvalue(s3_fs: FileSystemApi, test_output_bucket: str) -> None:
    config = create_config_with_mdoc(s3_fs, test_output_bucket, "anglesorted")
    parents = get_parents(config)
    setup_psp_generator(config, parents)

    actual = PerSectionParameterGenerator(config, parents).get_data()
    assert [entry["frame_acquisition_order"] for entry in actual] == [0, 1, 2, 3]
    assert [entry["raw_angle"] for entry in actual] == [entry["raw_angle"] for entry in expected_psp_output(True)]


def _match_all(raw_angles: list[float], mdoc_angles: list[float]) -> list[int]:
    mdoc_data = [SimpleNamespace(TiltAngle=angle) for angle in mdoc_angles]
    used: set[int] = set()
    out = []
    for raw_angle in raw_angles:
        index = PerSectionParameterGenerator._get_mdoc_index(raw_angle, mdoc_data, used)
        used.add(index)
        out.append(index)
    return out


@pytest.mark.parametrize(
    "raw_angles, mdoc_angles, expected",
    [
        # a tilt re-acquired at nearly the same angle: both round to 47.99 (10009, run 10)
        ([45.9919, 47.9921, 47.9931, 49.9934], [45.9919, 47.9921, 47.9931, 49.9934], [0, 1, 2, 3]),
        ([47.9931, 47.9921], [47.9921, 47.9931], [1, 0]),
        # rounded raw angles still pair with the closest unused section (the #515 close-angle case)
        ([6.08, 6.088, -6.02, -5.99], [-6.016, -5.9944, 6.0833, 6.09], [2, 3, 0, 1]),
    ],
)
def test_psp_mdoc_match_is_one_to_one(raw_angles: list[float], mdoc_angles: list[float], expected: list[int]) -> None:
    assert _match_all(raw_angles, mdoc_angles) == expected


def test_psp_mdoc_match_does_not_reuse_a_section() -> None:
    with pytest.raises(KeyError, match="already paired"):
        _match_all([47.9921, 47.9931], [47.9921, 50.0])
