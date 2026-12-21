from cryoet_alignment.io.imod.tilt import imod_range_to_list

from common.config import DepositionImportConfig


def resolve_excluded_sections(config: DepositionImportConfig, run_name: str, excluded_sections: str | None) -> set[int]:
    """
    The 0-based z indices for an `excluded_sections` config value: 1-based IMOD-style ranges (e.g. "1-5,57"), optionally
    a run data map template (e.g. "{excluded_sections}"). An empty value excludes nothing.
    """
    if not excluded_sections:
        return set()
    try:
        value = str(config.expand_string(run_name, excluded_sections)).strip()
    except KeyError as e:
        raise ValueError(f"Could not resolve excluded_sections {excluded_sections!r} for run {run_name}") from e
    if "{" in value:
        raise ValueError(f"Could not resolve excluded_sections {excluded_sections!r} for run {run_name}")
    sections = imod_range_to_list(value)
    if any(section < 1 for section in sections):
        raise ValueError(f"excluded_sections are 1-based, got {value!r} for run {run_name}")
    return {section - 1 for section in sections}
