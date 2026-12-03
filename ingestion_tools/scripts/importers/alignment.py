import os.path
from typing import TYPE_CHECKING, Any, Iterator, Optional

from cryoet_alignment.io.imod.tilt import imod_range_to_list

from common.alignment_converter import alignment_converter_factory
from common.config import DepositionImportConfig
from common.exceptions import TomogramNotFoundError
from common.finders import MultiSourceFileFinder
from common.id_helper import IdentifierHelper
from common.metadata import AlignmentMetadata
from importers.base_importer import BaseFileImporter
from importers.tiltseries import TiltSeriesImporter
from importers.voxel_spacing import VoxelSpacingImporter

if TYPE_CHECKING:
    from importers.tomogram import TomogramImporter


class AlignmentIdentifierHelper(IdentifierHelper):
    @classmethod
    def _get_container_key(cls, config: DepositionImportConfig, parents: dict[str, Any], *args, **kwargs) -> str:
        return "-".join(["alignment", parents["run"].get_output_path()])

    @classmethod
    def _get_metadata_glob(cls, config: DepositionImportConfig, parents: dict[str, Any], *args, **kwargs) -> str:
        run = parents["run"]
        metadata_glob = config.resolve_output_path("alignment_metadata", run, {"alignment_id": "*"})
        return metadata_glob

    @classmethod
    def _generate_hash_key(
        cls,
        container_key: str,
        metadata: dict[str, Any],
        parents: dict[str, Any],
        *args,
        **kwargs,
    ) -> str:
        return "-".join(
            [
                container_key,
                str(metadata.get("deposition_id", int(parents["deposition"].name))),
            ],
        )


class AlignmentImporter(BaseFileImporter):
    """
    The finder factory is a temp fix to allow multiple file paths to be passed to the importer. This behaviour should
    be refactored in the future. (https://github.com/chanzuckerberg/cryoet-data-portal/issues/1142)
    """

    type_key = "alignment"
    plural_key = "alignments"
    finder_factory = MultiSourceFileFinder
    has_metadata = True
    dir_path = "{dataset_name}/{run_name}/Alignments/{alignment_id}"
    metadata_path = os.path.join(dir_path, "alignment_metadata.json")

    def __init__(self, *args, file_paths: dict[str, str], **kwargs):
        super().__init__(*args, **kwargs)
        self.file_paths = file_paths
        self.identifier = AlignmentIdentifierHelper.get_identifier(self.config, self.metadata, self.parents)
        self.converter = alignment_converter_factory(
            self.config,
            self.metadata,
            list(self.file_paths.values()),
            self.parents,
            self.get_output_path(),
        )

    @classmethod
    def _finder_execution(
        cls,
        finder_configs: list[dict],
        config: DepositionImportConfig,
        **parents: dict[str, Any],
    ) -> Iterator["AlignmentImporter"]:
        # excluded_sections sits next to metadata/sources on the alignment entry, so attach it per entry.
        for finder_config in finder_configs:
            for item in super()._finder_execution([finder_config], config, **parents):
                item.set_excluded_sections(finder_config.get("excluded_sections"))
                yield item

    def set_excluded_sections(self, excluded_sections: str | None) -> None:
        """
        Leaves the given tilt-series sections out of the per-section alignment parameters.
        :param excluded_sections: 1-based IMOD-style ranges (e.g. "1-5,57"), optionally a run data map template.
        """
        if not excluded_sections:
            return
        run_name = self.parents["run"].name
        try:
            value = str(self.config.expand_string(run_name, excluded_sections)).strip()
        except KeyError as e:
            raise ValueError(f"Could not resolve excluded_sections {excluded_sections!r} for run {run_name}") from e
        if "{" in value:
            raise ValueError(f"Could not resolve excluded_sections {excluded_sections!r} for run {run_name}")
        sections = imod_range_to_list(value)
        if any(section < 1 for section in sections):
            raise ValueError(f"excluded_sections are 1-based, got {value!r} for run {run_name}")
        self.converter.excluded_sections = {section - 1 for section in sections}

    def import_metadata(self) -> None:
        if not self.is_import_allowed():
            print(f"Skipping import of {self.name} metadata")
            return
        metadata_path = self.get_metadata_path()
        try:
            meta = AlignmentMetadata(self.config.fs, self.get_deposition().name, self.get_base_metadata())
            meta.write_metadata(metadata_path, self.get_extra_metadata())
        except TomogramNotFoundError:
            print("Skipping creating metadata for default alignment with no source tomogram")

    def import_item(self) -> None:
        if not self.is_import_allowed():
            print(f"Skipping import of {self.name}")
            return

        if self.is_default_alignment() or not self.is_valid():
            print(
                f"Skipping importing alignment with path {self.file_paths} as it is either a default alignment or "
                "doesn't have dimension data",
            )
            return
        for path in self.file_paths.values():
            dest_filename = self.get_dest_filename(path)
            self.config.fs.copy(path, dest_filename)

    def get_dest_filename(self, path: str) -> str | None:
        if not path:
            return None
        run_name = self.parents["run"].name
        stem, ext = os.path.splitext(os.path.basename(path))
        if ext == ".com":
            # IMOD command files are told apart by program (tilt.com, newst.com) and the converter finds them by that
            # suffix, so keep it: {run}_tilt.com, {run}_newst.com. {run}.com would make them overwrite each other.
            return os.path.join(self.get_output_path(), f"{run_name}_{stem.split('_')[-1]}{ext}")
        return os.path.join(self.get_output_path(), run_name + ext)

    def get_extra_metadata(self) -> dict:
        extra_metadata = {
            "per_section_alignment_parameters": self.converter.get_per_section_alignment_parameters(),
            "alignment_path": self.config.to_formatted_path(self.converter.get_alignment_path()),
            "tilt_path": self.config.to_formatted_path(self.converter.get_tilt_path()),
            "tiltx_path": self.config.to_formatted_path(self.converter.get_tiltx_path()),
            "tiltseries_path": self.config.to_formatted_path(self.get_tiltseries_path()),
            "files": [self.config.to_formatted_path(self.get_dest_filename(path)) for path in self.file_paths.values()],
        }
        if "volume_dimension" not in self.metadata:
            extra_metadata["volume_dimension"] = self.get_tomogram_volume_dimension()
        for key, value in self.get_default_metadata().items():
            if key not in self.metadata:
                extra_metadata[key] = value
        return extra_metadata

    def get_tomogram_volume_dimension(self) -> dict:
        tomogram = self.get_tomogram()
        if not tomogram:
            # If no source tomogram is found don't create a default alignment metadata file.
            raise TomogramNotFoundError()
        voxel_size = round(tomogram.get_voxel_spacing().as_float(), 3)
        dim = tomogram.get_source_volume_info().get_dimensions()
        return {d: voxel_size * dim[d] for d in "xyz"}

    def is_default_alignment(self) -> bool:
        return "default" in self.file_paths

    def is_valid(self) -> bool:
        volume_dim = self.metadata.get("volume_dimension", {})
        return all(volume_dim.get(dim) for dim in "xyz") or self.get_tomogram() is not None

    def get_tomogram(self) -> Optional["TomogramImporter"]:
        # We are returning the first tomogram, as we only allow one alignment per deposition, and all the
        # tomograms imported for an ingestion config have the same dimensions as they are related to the same alignment.
        from importers.tomogram import TomogramImporter

        for voxel_spacing in VoxelSpacingImporter.finder(self.config, **self.parents):
            parents = {**self.parents, "voxel_spacing": voxel_spacing}
            for tomogram in TomogramImporter.finder(self.config, **parents):
                return tomogram
        return None

    def get_tiltseries_path(self) -> str | None:
        for ts in TiltSeriesImporter.finder(self.config, **self.parents):
            return ts.get_metadata_path()
        return None

    @classmethod
    def get_default_config(cls) -> list[dict]:
        return [
            {
                "metadata": cls.get_default_metadata(),
                "sources": [{"literal": {"value": ["default"]}}],
            },
        ]

    @classmethod
    def get_default_metadata(cls) -> dict[str, Any]:
        return {
            "affine_transformation_matrix": [
                [1, 0, 0, 0],
                [0, 1, 0, 0],
                [0, 0, 1, 0],
                [0, 0, 0, 1],
            ],
            "alignment_type": "GLOBAL",
            "is_portal_standard": False,
            "volume_offset": {"x": 0, "y": 0, "z": 0},
            "tilt_offset": 0,
            "x_rotation_offset": 0,
            "method_type": "undefined",
        }

    @classmethod
    def get_name_and_path(cls, metadata: dict, name: str, path: str, results: dict[str, str]) -> [str, str, dict]:
        paths = {filename: filename for filename in metadata.get("files", [])}
        return None, None, paths
