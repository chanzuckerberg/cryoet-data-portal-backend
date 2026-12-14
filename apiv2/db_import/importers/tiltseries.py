import os
from typing import Any

from database import models
from db_import.common.config import DBImportConfig
from db_import.common.finders import JsonDataFinder
from db_import.importers.base import IntegratedDBImporter, ItemDBImporter
from db_import.importers.base_importer import BaseDBImporter, StaleParentDeletionDBImporter
from db_import.importers.deposition import get_deposition
from db_import.importers.run import RunDBImporter

from platformics.database.models.base import Base


class PerSectionParametersItem(ItemDBImporter):
    id_fields = ["frame_id", "run_id", "tiltseries_id"]
    model_class = models.PerSectionParameters
    direct_mapped_fields = {
        "astigmatic_angle": ["astigmatic_angle"],
        "z_index": ["z_index"],
        "major_defocus": ["major_defocus"],
        "minor_defocus": ["minor_defocus"],
        "max_resolution": ["max_resolution"],
        "phase_shift": ["phase_shift"],
        "raw_angle": ["raw_angle"],
    }

    def load_computed_fields(self):
        self.model_args["tiltseries_id"] = self.input_data["tiltseries"].id
        run_id = self.input_data["tiltseries"].run_id
        self.model_args["run_id"] = run_id
        # query the database for the frame_id using run_id and acquisition_order
        self.model_args["frame_id"] = (
            self.config.get_db_session()
            .query(models.Frame)
            .filter_by(run_id=run_id, acquisition_order=self.input_data["frame_acquisition_order"])
            .one()
            .id
        )


class PerSectionParametersImporter(IntegratedDBImporter):
    finder = JsonDataFinder
    row_importer = PerSectionParametersItem
    clean_up_siblings = True

    def __init__(self, config, metadata_file_path: str, tiltseries: models.Tiltseries, **unused_parents):
        self.config = config
        self.parents = {"tiltseries": tiltseries}
        self.metadata_file_path = metadata_file_path

    def get_filters(self) -> dict[str, Any]:
        return {"tiltseries_id": self.parents["tiltseries"].id}

    def get_finder_args(self) -> dict[str, Any]:
        metadata_path = os.path.join(self.config.s3_prefix, self.metadata_file_path)
        return {
            "path": self.convert_to_finder_path(metadata_path),
            "list_key": ["per_section_parameter"],
        }


class TiltSeriesDBImporter(BaseDBImporter):
    def __init__(self, run_id: int, dir_prefix: str, parent: RunDBImporter, config: DBImportConfig):
        self.run_id = run_id
        self.dir_prefix = dir_prefix
        self.parent = parent
        self.config = config
        self.metadata = config.load_key_json(self.get_metadata_file_path())

    def get_metadata_file_path(self) -> str:
        return self.join_path(self.dir_prefix, "tiltseries_metadata.json")

    def get_data_map(self) -> dict[str, Any]:
        return {**self.get_direct_mapped_fields(), **self.get_computed_fields()}

    @classmethod
    def get_id_fields(cls) -> list[str]:
        # A run can have one tilt series per frame subset (e.g. the full tilt series and its even frame sum).
        return ["run_id", "frame_subset"]

    @classmethod
    def get_db_model_class(cls) -> type[Base]:
        return models.Tiltseries

    @classmethod
    def get_direct_mapped_fields(cls) -> dict[str, Any]:
        return {
            "acceleration_voltage": ["acceleration_voltage"],
            "binning_from_frames": ["binning_from_frames"],
            "pixel_spacing": ["pixel_spacing"],
            "spherical_aberration_constant": ["spherical_aberration_constant"],
            "microscope_manufacturer": ["microscope", "manufacturer"],
            "microscope_model": ["microscope", "model"],
            "microscope_energy_filter": ["microscope_optical_setup", "energy_filter"],
            "microscope_phase_plate": ["microscope_optical_setup", "phase_plate"],
            "microscope_image_corrector": ["microscope_optical_setup", "image_corrector"],
            "microscope_additional_info": ["microscope", "additional_info"],
            "camera_manufacturer": ["camera", "manufacturer"],
            "camera_model": ["camera", "model"],
            "tilt_step": ["tilt_step"],
            "tilting_scheme": ["tilting_scheme"],
            "tilt_axis": ["tilt_axis"],
            "total_flux": ["total_flux"],
            "data_acquisition_software": ["data_acquisition_software"],
            "related_empiar_entry": ["related_empiar_entry"],
            "tilt_series_quality": ["tilt_series_quality"],
            "aligned_tiltseries_binning": ["aligned_tiltseries_binning"],
            "size_x": ["size", "x"],
            "size_y": ["size", "y"],
            "size_z": ["size", "z"],
        }

    def get_first_match_file_name(self, file_extension_pattern: str):
        dir_prefix = self.dir_prefix
        if not dir_prefix.endswith("/"):
            dir_prefix = f"{dir_prefix}/"
        for key in self.config.glob_s3(dir_prefix, file_extension_pattern):
            return key

    def get_computed_fields(self) -> dict[str, Any]:
        tilt_max = float(self.metadata["tilt_range"]["max"])
        tilt_min = float(self.metadata["tilt_range"]["min"])
        extra_data = {
            "run_id": self.run_id,
            "tilt_min": round(tilt_min, 2),
            "tilt_max": round(tilt_max, 2),
            "tilt_range": round(abs(tilt_max - tilt_min), 2),
            "is_aligned": self.metadata.get("is_aligned") or False,
            "frame_subset": self.get_frame_subset(),
        }
        if mrc_path := self.metadata.get("mrc_file"):
            extra_data["s3_mrc_file"] = self.get_s3_url(mrc_path)
            extra_data["https_mrc_file"] = self.get_https_url(mrc_path)
            extra_data["file_size_mrc"] = self.get_file_size(mrc_path)
        else:
            # Tilt series ingested without MRC (--skip-mrc): clear the values of an earlier import that had an MRC.
            extra_data["s3_mrc_file"] = extra_data["https_mrc_file"] = extra_data["file_size_mrc"] = None

        if omezarr_path := self.metadata.get("omezarr_dir"):
            extra_data["s3_omezarr_dir"] = self.get_s3_url(omezarr_path)
            extra_data["https_omezarr_dir"] = self.get_https_url(omezarr_path)
            extra_data["file_size_omezarr"] = self.get_file_size(omezarr_path)

        if angle_list := self.get_first_match_file_name("*.rawtlt") or self.get_first_match_file_name("*.tlt"):
            extra_data["s3_angle_list"] = self.get_s3_url(angle_list)
            extra_data["https_angle_list"] = self.get_https_url(angle_list)

        if alignment_file_path := self.get_first_match_file_name("*.xf"):
            extra_data["s3_alignment_file"] = self.get_s3_url(alignment_file_path)
            extra_data["https_alignment_file"] = self.get_https_url(alignment_file_path)

        deposition = get_deposition(self.config, self.metadata.get("deposition_id"))
        extra_data["deposition_id"] = deposition.id

        return extra_data

    def get_frame_subset(self) -> str:
        # Tilt series metadata written before frame subsets existed has no frame_subset: those are full tilt series.
        return self.metadata.get("frame_subset") or "full"

    @classmethod
    def get_items(cls, run_id: int, run: RunDBImporter, config: DBImportConfig) -> list["TiltSeriesDBImporter"]:
        ts_dir_path = cls.join_path(run.dir_prefix, "TiltSeries")
        ts_prefixes = config.recursive_glob_prefix(ts_dir_path, "*/tiltseries_metadata.json")
        items = [cls(run_id, ts_prefix, run, config) for ts_prefix in sorted(ts_prefixes)]
        by_frame_subset: dict[str, str] = {}
        for item in items:
            frame_subset = item.get_frame_subset()
            if frame_subset in by_frame_subset:
                raise ValueError(
                    f"Run {run.dir_prefix} has more than one tilt series with frame_subset={frame_subset!r}: "
                    f"{by_frame_subset[frame_subset]} and {item.dir_prefix}",
                )
            by_frame_subset[frame_subset] = item.dir_prefix
        return items


class StaleTiltSeriesDeletionDBImporter(StaleParentDeletionDBImporter):
    ref_klass = TiltSeriesDBImporter

    def get_filters(self) -> dict[str, Any]:
        return {"run_id": self.parent_id}

    def children_tables_references(self) -> dict[str, None]:
        return {}
