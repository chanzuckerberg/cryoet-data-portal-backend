from typing import Any, Callable

import pytest as pytest
import sqlalchemy as sa
from database import models
from db_import.common.config import DBImportConfig
from db_import.tests.populate_db import (
    DATASET_ID,
    FRAME_ID,
    RUN1_ID,
    RUN3_ID,
    RUN3_TILTSERIES_ID,
    STALE_TILTSERIES_ID,
    TILTSERIES_ID,
    populate_run,
    populate_stale_frame_subset_tiltseries,
    populate_stale_per_section_parameters,
    populate_stale_run,
    populate_stale_tiltseries,
    populate_tiltseries,
)
from mypy_boto3_s3 import S3Client
from s3fs import S3FileSystem
from sqlalchemy.orm import Session

from platformics.database.models import Base


@pytest.fixture
def expected_tiltseries(http_prefix: str) -> dict[tuple[str, str], dict[str, Any]]:
    """Expected tilt series keyed by (run name, frame_subset)."""
    run1_full = {
        "acceleration_voltage": 300000,
        "aligned_tiltseries_binning": 3,
        "binning_from_frames": 1,
        "camera_manufacturer": "Gatan",
        "camera_model": "K2 Summit",
        "data_acquisition_software": "SerialEM",
        "deposition_id": 300,
        "https_angle_list": f"{http_prefix}/{DATASET_ID}/RUN1/TiltSeries/100/bar.rawtlt",
        "https_omezarr_dir": f"{http_prefix}/{DATASET_ID}/RUN1/TiltSeries/100/ts_foo.zarr",
        # populate_tiltseries created this row: the import updates it in place
        "id": TILTSERIES_ID,
        "is_aligned": True,
        "microscope_additional_info": "info about the scope",
        "microscope_energy_filter": "GIF Quantum LS",
        "microscope_image_corrector": "Foo",
        "microscope_manufacturer": "TFS",
        "microscope_model": "Krios",
        "microscope_phase_plate": "Volta Phase Plate",
        "pixel_spacing": 4.370,
        "related_empiar_entry": "EMPIAR-XYZ",
        "run_id": RUN1_ID,
        "s3_angle_list": f"s3://test-public-bucket/{DATASET_ID}/RUN1/TiltSeries/100/bar.rawtlt",
        "s3_omezarr_dir": f"s3://test-public-bucket/{DATASET_ID}/RUN1/TiltSeries/100/ts_foo.zarr",
        "spherical_aberration_constant": 2.7,
        "tilt_axis": 84.7,
        "tilt_max": 40.97,
        "tilt_min": -40.01,
        "tilt_range": 80.98,
        "tilt_series_quality": 5,
        "tilt_step": 2,
        "tilting_scheme": "Dose symmetric from 0.0 degrees",
        "total_flux": 122,
        "size_z": 31,
        "size_y": 3838,
        "size_x": 3708,
        "file_size_omezarr": 0,
        # RUN1/TiltSeries/100's metadata has no frame_subset: it defaults to full
        "frame_subset": "full",
        # RUN1's metadata has no mrc_file (ingested with --skip-mrc): the MRC fields must be None, although
        # populate_tiltseries set them.
    }
    run1_even = {
        **run1_full,
        "https_angle_list": f"{http_prefix}/{DATASET_ID}/RUN1/TiltSeries/101/bar.rawtlt",
        "https_omezarr_dir": f"{http_prefix}/{DATASET_ID}/RUN1/TiltSeries/101/ts_foo.zarr",
        "s3_angle_list": f"s3://test-public-bucket/{DATASET_ID}/RUN1/TiltSeries/101/bar.rawtlt",
        "s3_omezarr_dir": f"s3://test-public-bucket/{DATASET_ID}/RUN1/TiltSeries/101/ts_foo.zarr",
        "frame_subset": "even",
    }
    del run1_even["id"]
    run3_full = {
        "acceleration_voltage": 10000,
        "camera_manufacturer": "FEI",
        "camera_model": "FALCON",
        "data_acquisition_software": "leginon",
        "deposition_id": 300,
        "https_angle_list": f"{http_prefix}/{DATASET_ID}/RUN3/TiltSeries/100/bar.tlt",
        "https_mrc_file": f"{http_prefix}/{DATASET_ID}/RUN3/TiltSeries/100/ts_foo.mrc",
        "https_omezarr_dir": f"{http_prefix}/{DATASET_ID}/RUN3/TiltSeries/100/ts_foo.zarr",
        "is_aligned": False,
        "microscope_energy_filter": "TFS",
        "microscope_manufacturer": "FEI",
        "microscope_model": "Phantom",
        "pixel_spacing": 5.240,
        "s3_angle_list": f"s3://test-public-bucket/{DATASET_ID}/RUN3/TiltSeries/100/bar.tlt",
        "s3_mrc_file": f"s3://test-public-bucket/{DATASET_ID}/RUN3/TiltSeries/100/ts_foo.mrc",
        "s3_omezarr_dir": f"s3://test-public-bucket/{DATASET_ID}/RUN3/TiltSeries/100/ts_foo.zarr",
        "spherical_aberration_constant": 2.7,
        "tilt_axis": 56.4,
        "tilt_max": 33,
        "tilt_min": -33,
        "tilt_range": 66,
        "tilt_series_quality": 2,
        "tilt_step": 3,
        "tilting_scheme": "min to max tilt",
        "total_flux": 12,
        "file_size_omezarr": 0,
        "file_size_mrc": 0,
        "frame_subset": "full",
    }
    return {("RUN1", "full"): run1_full, ("RUN1", "even"): run1_even, ("RUN3", "full"): run3_full}


@pytest.fixture
def expected_per_section_parameters() -> dict[tuple[str, int], dict[str, Any]]:
    """Expected per section parameters keyed by (frame_subset of their RUN1 tilt series, z_index)."""
    from_metadata = {
        "z_index": 0,
        "frame_id": FRAME_ID,
        "run_id": RUN1_ID,
        "raw_angle": -52.01,
        "astigmatic_angle": 37.98,
        "major_defocus": 28.0,
        "max_resolution": 88.0,
        "minor_defocus": 37.98,
        "phase_shift": 2699.0,
    }
    # Both RUN1 tilt series have the same per section parameters (they share their frames).
    return {("full", 0): from_metadata, ("even", 0): from_metadata}


def verify_tiltseries_import(
    session: Session,
    dataset: models.Dataset,
    verify_model: Callable[[Base, dict[str, Any]], None],
    expected_tiltseries: dict[tuple[str, str], dict[str, Any]],
    expected_per_section_parameters: dict[tuple[str, int], dict[str, Any]],
) -> dict[tuple[str, str], models.Tiltseries]:
    actual_tiltseries = {
        (run.name, tiltseries.frame_subset): tiltseries
        for run in dataset.runs
        for tiltseries in sorted(run.tiltseries, key=lambda x: x.id)
    }
    assert sorted(actual_tiltseries) == sorted(expected_tiltseries)
    for key, tiltseries in actual_tiltseries.items():
        expected = expected_tiltseries[key]
        if "run_id" not in expected:
            expected["run_id"] = tiltseries.run_id
        verify_model(tiltseries, {**expected, "id": tiltseries.id} if "id" not in expected else expected)

    actual_per_section_parameters = {}
    for psp in session.scalars(
        sa.select(models.PerSectionParameters).order_by(
            models.PerSectionParameters.tiltseries_id,
            models.PerSectionParameters.z_index,
        ),
    ).all():
        actual_per_section_parameters[(psp.tiltseries.frame_subset, psp.z_index)] = psp
        assert psp.run_id == RUN1_ID
    assert sorted(actual_per_section_parameters) == sorted(expected_per_section_parameters)
    for key, psp in actual_per_section_parameters.items():
        expected = {
            **expected_per_section_parameters[key],
            "id": psp.id,
            "tiltseries_id": actual_tiltseries[("RUN1", key[0])].id,
        }
        verify_model(psp, expected)
    return actual_tiltseries


# Tests addition of new tiltseries, and updating entries already existing in db
def test_import_tiltseries(
    sync_db_session: Session,
    verify_dataset_import: Callable[[list[str]], models.Dataset],
    verify_model: Callable[[Base, dict[str, Any]], None],
    expected_tiltseries: dict[tuple[str, str], dict[str, Any]],
    expected_per_section_parameters: dict[tuple[str, int], dict[str, Any]],
) -> None:
    populate_tiltseries(sync_db_session)
    sync_db_session.commit()
    actual = verify_dataset_import(import_tiltseries=True)
    actual_tiltseries = verify_tiltseries_import(
        sync_db_session,
        actual,
        verify_model,
        expected_tiltseries,
        expected_per_section_parameters,
    )
    # The pre-existing (full) tilt series keeps its id, the even frame sum is a new row in the same run.
    assert actual_tiltseries[("RUN1", "full")].id == TILTSERIES_ID
    assert actual_tiltseries[("RUN1", "even")].id != TILTSERIES_ID


# Tests addition of new tiltseries, updating entries already existing in db, and deletion of stale entries
def test_import_tiltseries_stale_deletion(
    sync_db_session: Session,
    verify_dataset_import: Callable[[list[str]], models.Dataset],
    verify_model: Callable[[Base, dict[str, Any]], None],
    expected_tiltseries: dict[tuple[str, str], dict[str, Any]],
    expected_per_section_parameters: dict[tuple[str, int], dict[str, Any]],
) -> None:
    populate_tiltseries(sync_db_session)
    populate_stale_run(sync_db_session)
    populate_stale_tiltseries(sync_db_session)
    populate_stale_per_section_parameters(sync_db_session)
    populate_stale_frame_subset_tiltseries(sync_db_session)
    sync_db_session.commit()
    expected_tiltseries[("RUN3", "full")]["id"] = RUN3_TILTSERIES_ID
    expected_tiltseries[("RUN3", "full")]["run_id"] = RUN3_ID
    actual = verify_dataset_import(import_tiltseries=True)
    actual_tiltseries = verify_tiltseries_import(
        sync_db_session,
        actual,
        verify_model,
        expected_tiltseries,
        expected_per_section_parameters,
    )
    assert actual_tiltseries[("RUN1", "full")].id == TILTSERIES_ID
    # RUN3's full tilt series is updated in place, its stale even frame sum is deleted.
    assert actual_tiltseries[("RUN3", "full")].id == RUN3_TILTSERIES_ID
    assert sync_db_session.get(models.Tiltseries, STALE_TILTSERIES_ID) is None


# Two tilt series directories in a run that resolve to the same frame_subset (here: no frame_subset, i.e. full).
def test_import_tiltseries_duplicate_frame_subset(
    s3_client: S3Client,
    verify_dataset_import: Callable[[list[str]], models.Dataset],
) -> None:
    bucket = "test-public-bucket"
    source_key = f"{DATASET_ID}/RUN1/TiltSeries/100/tiltseries_metadata.json"
    duplicate_key = f"{DATASET_ID}/RUN1/TiltSeries/102/tiltseries_metadata.json"
    s3_client.copy_object(Bucket=bucket, Key=duplicate_key, CopySource={"Bucket": bucket, "Key": source_key})
    # s3fs instances (and their directory listings) are cached across tests: drop them so the copy is seen, and so
    # later tests don't see it.
    S3FileSystem.clear_instance_cache()
    try:
        with pytest.raises(ValueError, match="more than one tilt series with frame_subset='full'"):
            verify_dataset_import(import_tiltseries=True)
    finally:
        s3_client.delete_object(Bucket=bucket, Key=duplicate_key)
        S3FileSystem.clear_instance_cache()


# Alignments point at the full tilt series, should a path ever match more than one tilt series of the run.
def test_get_tiltseries_by_path_prefers_full(sync_db_session: Session) -> None:
    populate_run(sync_db_session)
    ts_dir = f"s3://test-public-bucket/{DATASET_ID}/RUN1/TiltSeries/100"
    kwargs = {
        "run_id": RUN1_ID,
        "acceleration_voltage": 100,
        "spherical_aberration_constant": 1.0,
        "microscope_manufacturer": "FEI",
        "microscope_model": "unknown",
        "microscope_energy_filter": "unknown",
        "camera_manufacturer": "unknown",
        "camera_model": "unknown",
        "tilt_min": 0,
        "tilt_max": 0,
        "tilt_range": 0,
        "tilt_step": 0,
        "tilt_axis": 1.0,
        "tilt_series_quality": 3,
        "total_flux": 0,
        "is_aligned": False,
        "pixel_spacing": 0.3,
        "tilting_scheme": "unknown",
        "data_acquisition_software": "unknown",
    }
    even = models.Tiltseries(frame_subset="even", s3_omezarr_dir=f"{ts_dir}/ts_even.zarr", **kwargs)
    full = models.Tiltseries(frame_subset="full", s3_omezarr_dir=f"{ts_dir}/ts_foo.zarr", **kwargs)
    sync_db_session.add_all([even, full])
    sync_db_session.flush()
    config = DBImportConfig(None, None, "test-public-bucket", "https://foo.com", sync_db_session)
    path = f"{DATASET_ID}/RUN1/TiltSeries/100/tiltseries_metadata.json"
    assert config.get_tiltseries_by_path(path, RUN1_ID) == full.id
