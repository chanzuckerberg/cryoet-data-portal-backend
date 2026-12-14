# Data Ingestion Process

---

## What is S3 Ingestion?

S3 ingestion is the process by which data deposited by researchers to CryoET platform is ingested, transformed, and stored in a standardized format.

The ingestion process can start when the deposited data is available in an s3 bucket that is either,
- Owned by CZI.
- A third-party bucket that grants **read access** to CZI's ingestion process.


### Configuration File

A YAML configuration file is used to define the specifics of the data transformation process. This file provides the following for each of the entities in the deposition:
- **Metadata**: Information from data depositors on experimental conditions, and methods used in generating this data. It also provides the type of data for some entities, to help the ingestion process handle it accordingly.
- **Source**: Location of individual assets within the source bucket.

This configuration ensures that the data is ingested and transformed correctly for each deposition. These configs are stored in the [dataset_config folder](./../dataset_configs).

---

## Why Standardize the Data?

Researchers often organize their data in unique ways and may use different formats. However, to provide a **consistent and seamless experience** for users on the CryoET platform, it is essential to standardize the data.

### Reasons for Standardization:
- **Data Organization**: Researchers have different strategies for organizing and naming their data files.
- **Format Diversity**: Researchers may submit data in a variety of formats, which need to be standardized for compatibility.

By transforming the data into **consistent formats** and **structured folder layouts**, we ensure that users can easily navigate and utilize the data on the CryoET platform. This structured approach guarantees that researchers' raw data can be ingested, transformed, and presented in a unified manner for consistent use within the CryoET platform.

---
## Data Inputs

Data deposition from contributors can fall into two categories:

1. Data created by running experiments and generating new image data.
2. Data created by building on the data surfaced on the portal.

The data ingestion process handles both types seamlessly.

### 1. Adding a Completely New Dataset

This scenario occurs when a deposition introduces an entirely new dataset. In this case, the ingestion process will:

- Create all necessary assets for the dataset in the destination from scratch.
- Assume no pre-existing assets in the destination for the dataset.
- Ingest all asset blocks defined in the configuration file, creating corresponding new assets in the destination.

### 2. Adding New Assets to an Existing Dataset

In this case, the deposition adds new assets (e.g., annotations, tomograms) to an already existing dataset. The process works as follows:

- The dataset and related assets must already exist in the destination.
- The configuration spec will reference the existing dataset in the configuration, and expect them in the destination.
- Only new entities that are not a reference to existing items in the destination will be added.

----

## Data Outputs
The ingestion process is modular, and each entity produces one or both of the following in the destination bucket:
1. Standardized entity
2. Metadata file

### 1. Standardized Entity
A standardized entity refers to the transformed version of the original entity from the source. The transformation process ensures that the entity adheres to a standardized format suitable for further use.

**Example**: A tomogram in the source may be in the MRC format. The standardized output would include both MRC and Zarr formats, with standardized headers.

**Zarr format**: two ingestion modes, selected with `--dca/--no-dca` on `standardize_dirs.py convert` and `enqueue_runs.py queue`. Sources may be Zarr v2 or v3 in either mode.

**Default (`--no-dca`)**: Zarr v2 / OME-NGFF 0.4, unchanged from before.
- Every volume is written as a 3-level pyramid (100 %, 50 % and 25 % scale) with scale-only transforms and Blosc lz4.
- Tomograms and tilt series are `float32`. Chunks are 256³, or 1 × 1024 × 1024 for tilt series, and tilt series are not binned in z.
- The viewer config takes its 2D contrast from the MRC header.

**`--dca`**: Zarr v3 / [OME-NGFF 0.5](https://ngff.openmicroscopy.org/0.5/) (metadata in `zarr.json`).
- Tomograms and tilt series follow the cryoET storage profile v0.1 of the DCA spec (`docs/cryoet/v0.1` in [dynamic-cell-atlas-specs](https://github.com/chanzuckerberg/dynamic-cell-atlas-specs); implemented in `scripts/common/cryoet_profile.py`). The `dca` block carries the profile's fields. DCA's channel metadata and experimental-metadata blocks are not written yet:
  - **Tomograms**: 5-D `[t, c, z, y, x]` arrays of `int16` codes centred on the mean; `value = add_offset + scale_factor * code` with the netCDF/CF attributes of each level array. Integer-valued sources whose values lie within ±32767 of their rounded mean are stored losslessly with `scale_factor = 1`; other volumes, including integer ones spanning more than that, are scaled to the int16 range (RMS error `scale_factor/√12`, about 1e-4 of the standard deviation), and volumes with NaN/inf or values beyond 1000 standard deviations are rejected. Levels `0..K` (`K >= 2`) are 2x mean-binned, with translations that place voxel centres exactly; 128³ chunks in shards of up to 2048 in y and x; zstd.
  - **Tilt series**: 3-D `float32` as acquired; levels Fourier-cropped by `2^k` in y and x; one shard of 128 x 128 chunks per tilt image; Blosc lz4.
  - Both carry a `dca` block with the profile declaration and image statistics (per level, and per tilt image for tilt series), in stored units. Neuroglancer displays the stored values, so viewer contrast limits for tomograms are in code units. The block is defined in LinkML in `schema/dca_metadata` (see the schema README).
- Segmentation masks keep their 3-level pyramids, data types and 256³ chunks in Zarr v3. Label values of instance masks are stored under `ome["image-label"]`.

In both modes the MRC files are the same: level 0 of the source as `float32` (masks: their integer type).

**No MRC (`--skip-mrc`, requires `--dca`)**: tomograms, tilt series and segmentation masks are written as OME-Zarr only, with no MRC file. The metadata records none: tomogram and tilt-series metadata have no `mrc_file`, and the `files` of segmentation masks list only the zarr. The viewer config takes voxel size and dimensions from the zarr and its 2D contrast from the stored statistics, which is why `--dca` is required. The `data_validation` tests skip their MRC checks for such images. Loading the records into the database needs a `db_import` that accepts a missing `mrc_file`. Gains and frames are copied as before. `--no-write-mrc` is different: it only skips rewriting MRC files that already exist, and still records them.

**Several tilt series per run (frame subsets)**: a run can have one tilt series per frame subset. For example, the full tilt series can sit next to its even (and odd) frame-sum versions for denoising. The curator decides which file is which: each `tiltseries` entry of the config has its own source glob and labels its tilt series with `frame_subset` (`full`, `even` or `odd`). An entry without `frame_subset` is `full`, so existing configs are unchanged. Any combination is allowed, e.g. full + even, as long as a run has at most one tilt series per subset. Frames, mdoc, gains, rawtlt, CTF and the alignment are shared:
- rawtlt and CTF are copied into each tilt series directory;
- each tilt series gets the same per-section parameters;
- the run's alignment refers to the full tilt series (if there is none, to the first one).
```yaml
tiltseries:
- metadata: &ts_meta
    ...                                  # no frame_subset: full
  sources:
  - source_glob:
      list_glob: tiltseries/{run_name}.mrc
- metadata:
    <<: *ts_meta
    frame_subset: even
  sources:
  - source_glob:
      list_glob: tiltseries/{run_name}_EVN.mrc
```
Identifiers are assigned in config order (`TiltSeries/100`, `101`, ...). On re-ingestion, existing tilt series keep their identifiers. Two sources that resolve to the same tilt series directory raise an error.

- **Multiple Outputs**: Some entities may produce multiple standardized outputs (e.g., different file formats), while others may only produce a single output.
- **No Standardized Output**: Certain entities do not undergo standardization, as they serve primarily as containers for grouping other data. These entities do not have a transformed output, but are crucial for the organization of the data. Examples of such entities include: `Deposition`, `Dataset`, and `Run`

### 2. Metadata File
The metadata file is a **JSON** file that contains information about the entity. Not all entities will have an associated metadata file

#### Content:
The metadata file combines two sources of information:
- Information provided by the data contributor in the configuration file.
- Information extracted from the ingested asset itself during the ingestion process.

#### Purpose:
The metadata file is essential for maintaining context and additional details about the entity, which can be useful during the ingestion of other entities, or for other workflows.

---

## How are the different entities related?

This graph organizes the different assets relationships at a high level, making it easy to understand the dependencies.

The mermaid diagram here represents the relationship between different assets that can be deposited by the researchers. To learn more about each of these entities, refer to the [python client documentation](https://chanzuckerberg.github.io/cryoet-data-portal/cryoet_data_portal_docsite_data.html#data-organization).

```mermaid
erDiagram
    Deposition ||--}o Tomogram : ""
    Deposition ||--}o Dataset : ""
    Deposition ||--}o Annotation : ""

    Dataset ||--}| Run : ""

    Run ||--}o Gain : ""
    Run ||--}o Frame : ""
    Run || --}o CollectionMetadata : ""
    Run ||--}o Tiltseries : ""
    Run ||--}o Tomogram : ""
    Run ||--}o Alignment : ""
    Run ||--}o VoxelSpacing : ""
    Run ||--}o Annotation : ""

    Tiltseries ||--}o RawTilt : ""

    Alignment ||--}o Tomogram : ""
    Alignment ||--}o Annotation : ""

    VoxelSpacing ||--}o Tomogram : ""
    VoxelSpacing ||--}o Annotation : ""
```

**Note:** This diagram does not include components generated by the ingestion process like images, visualization assets.

------

## Ingestion Workflow

This section outlines some of the key concepts in the ingestion process.

### 1. Hierarchical Processing
The script processes entities from the root level (deposition) to the leaf level (frames, tiltseries, tomograms, annotations, etc.) (ie) It starts from the **deposition**, moves to the **dataset**, then to the **run**, and finally processes individual assets.
This process remains consistent whether you're adding a completely new dataset or augmenting an existing one.

**The order of the ingestion of the entities is very important as they are dependencies.**

### 2. Execution Flow of Entities:
When processing an entity, the script follows a standard sequence of steps:
1. Create standardized output (if the entity supports that).
2. Process child entities (if the entity has children).
3. Write metadata file (if the entity supports metadata).

### 3. Finders

The finders are responsible for locating the source files for an entity, you can learn more about the finders in the [finders documentation](./../scripts/common/finders.md).

### 4. Importers
- The importers are responsible for transforming the data from the source to the destination and generating the metadata.
- Each entity has its own importer.

The two primary methods of the importers are:
1. `import_item`: Creates the standardized output for the entity.
2. `import_metadata`: Creates the metadata file for the entity.

You can find the definition of the importers in the [scripts.importers directory](./../scripts/importers).

### Additional Notes
- The process is modular, allowing for easy updates or additions to the workflow.
- The script is designed to handle processing of all or a specified subset of entities.

---

## Implementation

The implementation of the ingestion process can be found in the [standardize_dirs.py](./../scripts/standardize_dirs.py) script.

### Running the script

**Note:** You can learn more about out how to run this script in [standardize_dirs documentation](./standardize_dirs.md).

---

## Output directory structure

Metadata file and directory layout specs:

<pre>
.
├── [dataset_id]/
│   ├── [run_name]/
│   │   ├── Alignments/
│   │   │   └── [alignment_id]/
│   │   │       ├── alignment_metadata.json
│   │   │       └── [name_in_source].(aln|xf|tlt|json|xtilt|com)
│   │   ├── Frames/
│   │   │   ├── [name_in_source].(tiff|eer|mrc)
│   │   │   ├── [name_in_source].mdoc
│   │   │   └── frames_metadata.json
│   │   ├── Gains/
│   │   │   └── [name_in_source]_gain.(mrc|gain|dm4)
│   │   ├── Reconstructions/
│   │   │   └── VoxelSpacingXX.XXX/
│   │   │       ├── Annotations/
│   │   │       │   └── [annotation_id]/
│   │   │       │       ├── annotation_files
│   │   │       │       └── <annotation_key>.json (metadata file)
│   │   │       ├── Images/
│   │   │       │   └── [tomogram_id]/
│   │   │       │       ├── key-photo-expanded.png
│   │   │       │       ├── key-photo-original.png
│   │   │       │       ├── key-photo-thumbnail.png
│   │   │       │       └── key-photo-snapshot.png
│   │   │       ├── NeuroglancerPrecompute/
│   │   │       │   ├── [annotation_id]-shape_precompute
│   │   │       │   └── [tomogram_id]-neuroglancer-config.json
│   │   │       └── Tomograms/
│   │   │           └── [tomogram_id]/
│   │   │               ├── tomogram-metadata.json
│   │   │               ├── [run_name].zarr/
│   │   │               │   └── subdirectories according to <a href="https://ngff.openmicroscopy.org/0.4/">OME-NGFF 0.4</a> (Zarr v2) at 100%, 50% and 25% scale; with --dca a Zarr v3 / <a href="https://ngff.openmicroscopy.org/0.5/">OME-NGFF 0.5</a> image (cryoET storage profile): int16 codes, levels 0..K
│   │   │               └── [run_name].mrc
│   │   ├── TiltSeries/
│   │   │   └── [tiltseries_id]/
│   │   │       ├── [run_name].mrc
│   │   │       ├── [run_name].zarr/
│   │   │       │   └── subdirectories according to <a href="https://ngff.openmicroscopy.org/0.4/">OME-NGFF 0.4</a> (Zarr v2) at 100%, 50% and 25% scale; with --dca a Zarr v3 / <a href="https://ngff.openmicroscopy.org/0.5/">OME-NGFF 0.5</a> image (cryoET storage profile): float32, Fourier-cropped levels 0..K in y, x
│   │   │       ├── tiltseries_metadata.json
│   │   │       └── [name_in_source].rawtlt
│   │   └── run_metadata.json
│   ├── Images/
│   │   ├── snapshot.png
│   │   └── thumbnail.png
│   └── dataset_metadata.json
└── DepositionMetadata/
    └── [deposition-id]/
        ├── deposition_metadata.json
        └── Images/
            ├── snapshot.png
            └── thumbnail.png
</pre>
