"""
Several tilt series per run, one per frame subset (e.g. the full tilt series and its even frame-sum version). The curator
labels each tiltseries entry of the config with frame_subset (absent means full); frames, mdoc, rawtlt, CTF and the
alignment are shared.
"""

import copy
import json
import os
from typing import Any

import pytest
import yaml
from importers.alignment import AlignmentImporter
from importers.collection_metadata import CollectionMetadataImporter
from importers.ctf import CtfImporter
from importers.frame import FrameImporter
from importers.gain import GainImporter
from importers.rawtilt import RawTiltImporter
from importers.run import RunImporter
from importers.tiltseries import TiltSeriesImporter
from importers.utils import IMPORTERS
from mypy_boto3_s3 import S3Client
from standardize_dirs import do_import

from common.config import DepositionImportConfig
from common.fs import FileSystemApi
from tests.s3_import.util import get_children, get_data_from_s3, get_run_and_parents

FIXTURES_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "fixtures")
TS_SOURCE = "metadata/{run_name}.st"

# Run-level importers needed for tilt series and alignment metadata.
RUN_TREE = {
    RunImporter: {
        GainImporter: {},
        CollectionMetadataImporter: {},
        FrameImporter: {},
        TiltSeriesImporter: {
            CtfImporter: {},
            RawTiltImporter: {},
        },
        AlignmentImporter: {},
    },
}
RUN_IMPORTERS = {RunImporter, GainImporter, CollectionMetadataImporter, FrameImporter, TiltSeriesImporter, CtfImporter,
                 RawTiltImporter, AlignmentImporter}


def make_config(
    s3_fs: FileSystemApi,
    test_output_bucket: str,
    tmp_path,
    entries: list[tuple[str | None, str]],
) -> DepositionImportConfig:
    """dataset1.yaml with one tiltseries entry per (frame_subset, source glob)."""
    with open(os.path.join(FIXTURES_DIR, "dataset1.yaml")) as f:
        config_data = yaml.safe_load(f)
    template = config_data["tiltseries"][0]
    config_data["tiltseries"] = []
    for frame_subset, source in entries:
        entry = copy.deepcopy(template)
        if frame_subset:
            entry["metadata"]["frame_subset"] = frame_subset
        entry["sources"] = [{"source_glob": {"list_glob": source}}]
        config_data["tiltseries"].append(entry)
    config_path = tmp_path / "frame_subsets.yaml"
    config_path.write_text(yaml.safe_dump(config_data))
    return DepositionImportConfig(
        s3_fs, str(config_path), f"{test_output_bucket}/output", "test-public-bucket", IMPORTERS,
    )


def run_import(config: DepositionImportConfig) -> dict[str, Any]:
    parents = get_run_and_parents(config)
    del parents["run"]
    kwargs = {"filter_run_name": ["TS_run1"]}
    do_import(config, RUN_TREE, RUN_IMPORTERS, RUN_IMPORTERS, RUN_IMPORTERS, kwargs, parents)
    return parents


def read_json(s3_client: S3Client, bucket: str, key: str) -> dict[str, Any]:
    return json.loads(get_data_from_s3(s3_client, bucket, key).read())


def run_prefix() -> str:
    return "output/10001/TS_run1"


@pytest.mark.parametrize(
    "subsets, expected_alignment_ts",
    [
        # the main case: the full tilt series and its even frame-sum version
        ([None, "even"], 100),
        ([None, "even", "odd"], 100),
        # the full tilt series listed last still gets the alignment
        (["even", None], 101),
        (["even", "odd", "full"], 102),
        # no full tilt series: the alignment refers to the first one
        (["even"], 100),
    ],
    ids=["full_even", "full_even_odd", "even_full", "even_odd_full", "even_only"],
)
@pytest.mark.parametrize("dca", [False, True], ids=["zarr_v2", "dca"])
def test_frame_subsets(
    s3_fs: FileSystemApi,
    s3_client: S3Client,
    test_output_bucket: str,
    tmp_path,
    subsets: list[str | None],
    expected_alignment_ts: int,
    dca: bool,
) -> None:
    config = make_config(s3_fs, test_output_bucket, tmp_path, [(subset, TS_SOURCE) for subset in subsets])
    config.dca = dca
    run_import(config)

    ts_prefix = f"{run_prefix()}/TiltSeries"
    assert get_children(s3_client, test_output_bucket, ts_prefix) == {str(100 + i) for i in range(len(subsets))}
    psps = []
    for i, subset in enumerate(subsets):
        prefix = f"{ts_prefix}/{100 + i}"
        files = get_children(s3_client, test_output_bucket, prefix)
        assert {"TS_run1.zarr", "TS_run1.mrc", "TS_run1.rawtlt", "TS_run1_CTFFIND_ctf.txt",
                "tiltseries_metadata.json"} <= files
        metadata = read_json(s3_client, test_output_bucket, f"{prefix}/tiltseries_metadata.json")
        if subset is None:
            # config entries without frame_subset write the metadata as before
            assert "frame_subset" not in metadata
        else:
            assert metadata["frame_subset"] == subset
        assert metadata["omezarr_dir"] == f"10001/TS_run1/TiltSeries/{100 + i}/TS_run1.zarr"
        assert metadata["raw_tlt_path"] == f"10001/TS_run1/TiltSeries/{100 + i}/TS_run1.rawtlt"
        assert metadata["frames_count"] == 5
        psps.append(metadata["per_section_parameter"])
    # frames, mdoc, rawtlt and CTF are shared, so is the per-section information
    assert all(psp == psps[0] for psp in psps)

    # one alignment per run, linked to the full tilt series
    assert get_children(s3_client, test_output_bucket, f"{run_prefix()}/Alignments") == {"100"}
    alignment = read_json(s3_client, test_output_bucket, f"{run_prefix()}/Alignments/100/alignment_metadata.json")
    assert alignment["tiltseries_path"] == f"10001/TS_run1/TiltSeries/{expected_alignment_ts}/tiltseries_metadata.json"


@pytest.mark.parametrize(
    "existing, subsets, expected_ids",
    [
        # tilt series written before frame subsets existed keep their id, the even version gets the next one
        ({}, [None, "even"], [100, 101]),
        ({"frame_subset": "full"}, [None, "even"], [100, 101]),
        # an existing even tilt series keeps its id
        ({"frame_subset": "even"}, [None, "even"], [101, 100]),
    ],
    ids=["legacy_full", "explicit_full", "existing_even"],
)
def test_frame_subset_ids_on_reingest(
    s3_fs: FileSystemApi,
    s3_client: S3Client,
    test_output_bucket: str,
    tmp_path,
    existing: dict[str, Any],
    subsets: list[str | None],
    expected_ids: list[int],
) -> None:
    config = make_config(s3_fs, test_output_bucket, tmp_path, [(subset, TS_SOURCE) for subset in subsets])
    parents = get_run_and_parents(config)
    key = f"{run_prefix()}/TiltSeries/100/tiltseries_metadata.json"
    body = json.dumps({"deposition_id": int(parents["deposition"].name), **existing}).encode("utf-8")
    s3_client.put_object(Bucket=test_output_bucket, Key=key, Body=body)

    tiltseries = list(TiltSeriesImporter.finder(config, **parents))
    assert [ts.identifier for ts in tiltseries] == expected_ids


@pytest.mark.parametrize(
    "subsets",
    [[None, None], ["even", "even"]],
    ids=["two_full", "two_even"],
)
def test_same_frame_subset_twice_fails(
    s3_fs: FileSystemApi,
    test_output_bucket: str,
    tmp_path,
    subsets: list[str | None],
) -> None:
    # two different sources labelled with the same frame subset would overwrite each other
    sources = [TS_SOURCE, "tomograms/{run_name}.rec"]
    config = make_config(s3_fs, test_output_bucket, tmp_path, list(zip(subsets, sources, strict=True)))
    parents = get_run_and_parents(config)
    first, second = TiltSeriesImporter.finder(config, **parents)
    assert first.identifier == second.identifier
    first.import_item()
    with pytest.raises(ValueError, match="at most one tilt series per frame_subset"):
        second.import_item()
