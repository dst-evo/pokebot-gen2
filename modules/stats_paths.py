"""Resolve statistics ownership without loading a ROM or starting the emulator."""

from pathlib import Path

from ruamel.yaml import YAML


def logging_file(profile: Path) -> Path:
    local = profile / "logging.yml"
    return local if local.is_file() else profile.parent / "logging.yml"


def shared_stats_owner(profile: Path) -> str:
    file = logging_file(profile)
    if not file.is_file():
        return ""
    settings = YAML(typ="safe").load(file) or {}
    return (settings.get("shared_stats_database") or "").strip()


def stats_database_path(profile: Path, shared: str | None = None) -> Path:
    owner = shared_stats_owner(profile) if shared is None else shared.strip()
    if not owner or owner == profile.name:
        return profile / "stats.db"
    directory = profile.parent / owner
    if Path(owner).name != owner or owner == ".." or not directory.is_dir():
        raise RuntimeError(
            f"`shared_stats_database` in logging.yml names the profile `{owner}`, "
            f"but there is no profile directory at {directory}."
        )
    return directory / "stats.db"


def detach_stats(source: Path, destination: Path) -> None:
    """Keep the effective logging options while clearing any link on a profile copy."""
    file = logging_file(source)
    if file.is_file():
        yaml = YAML()
        settings = yaml.load(file) or {}
        if settings.get("shared_stats_database"):
            settings["shared_stats_database"] = ""
            yaml.dump(settings, destination / "logging.yml")
