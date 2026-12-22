import hashlib
import sys
from dataclasses import dataclass
from datetime import datetime
from zipfile import ZipFile

import requests

from installation import APP, install

from modules.console import console
from modules.runtime import get_base_path, is_interactive
from modules.version import pokebot_version

# Module `exceptions` is not being used, but it needs to be imported because otherwise `modules.console`
# runs into a circular import issue.

# Releases are looked up in this fork, never in upstream (40Cakes/pokebot-gen3): installing an
# upstream release would replace this Gen 1/2 bot with the Gen 3 one.
UPDATE_REPOSITORY = "dst-evo/pokebot-gen2"


@dataclass
class ReleaseInfo:
    tag_name: str
    release_url: str
    download_url: str
    download_filename: str
    created_at: datetime
    # The release's `.sha256` file. Without one, the download is refused (see fetch_release_from_github).
    checksum_url: str = ""


def release_asset_names(tag_name: str) -> tuple[str, str]:
    """The bot zip and its checksum file, as .github/workflows/release-when-tag-pushed.yml names them."""
    zip_name = f"pokebot-gen2-{tag_name}.zip"
    return zip_name, f"{zip_name}.sha256"


def get_last_update_check_datetime() -> datetime | None:
    check_file_path = get_base_path() / ".last-update-check"
    if not check_file_path.is_file():
        return None

    try:
        with open(check_file_path, "r") as file:
            result = datetime.fromisoformat(file.read())
        return result
    except Exception:
        return None


def _write_last_update_check() -> None:
    try:
        with open(get_base_path() / ".last-update-check", "w") as file:
            file.write(str(datetime.now()))
    except OSError:
        pass


def get_most_recent_release_on_github() -> ReleaseInfo | None:
    try:
        response = requests.get(f"https://api.github.com/repos/{UPDATE_REPOSITORY}/releases/latest", timeout=10)
        if response.status_code == 404:
            # The repository has not published any release yet, so there is nothing to update to.
            _write_last_update_check()
            return None
        if response.status_code != 200:
            return None
        data = response.json()
        created_at = datetime.fromisoformat(data["created_at"])
    except Exception as e:
        console.print(f"[bold yellow]Error while checking for updates:[/] [yellow]{str(e)}[/]")
        return None

    _write_last_update_check()

    if "html_url" not in data or "tag_name" not in data:
        return None

    # Only a release that ships the bot zip and its checksum, named as the release workflow names
    # them, can be installed: GitHub's own source archives or some other zip are not something we
    # can safely extract over the bot.
    zip_name, checksum_name = release_asset_names(data["tag_name"])
    download_urls = {
        asset["name"]: asset["browser_download_url"]
        for asset in data.get("assets", [])
        if "name" in asset and "browser_download_url" in asset
    }
    if zip_name not in download_urls or checksum_name not in download_urls:
        return None

    return ReleaseInfo(
        tag_name=data["tag_name"],
        release_url=data["html_url"],
        download_url=download_urls[zip_name],
        download_filename=zip_name,
        created_at=created_at,
        checksum_url=download_urls[checksum_name],
    )


def fetch_release_from_github(release_info: ReleaseInfo) -> bool:
    """Downloads the release's zip and writes it next to the bot only if it matches the release's checksum."""
    try:
        zip_response = requests.get(release_info.download_url, timeout=60)
        if zip_response.status_code != 200:
            raise requests.RequestException(f"HTTP {zip_response.status_code} for {release_info.download_url}")
        checksum_response = requests.get(release_info.checksum_url, timeout=60)
        if checksum_response.status_code != 200:
            raise requests.RequestException(f"HTTP {checksum_response.status_code} for {release_info.checksum_url}")
    except requests.RequestException as e:
        console.print(f"[bold yellow]Error while downloading update:[/] [yellow]{str(e)}[/]")
        return False

    # The `.sha256` file is `sha256sum`'s output: the hash, then the file name.
    expected = checksum_response.content.decode("utf-8", errors="replace").split()
    actual = hashlib.sha256(zip_response.content).hexdigest()
    if len(expected) == 0 or expected[0].lower() != actual:
        console.print("[bold yellow]The downloaded update does not match its checksum, not installing it.[/]")
        return False

    try:
        with open(get_base_path() / release_info.download_filename, "wb") as file:
            file.write(zip_response.content)
    except OSError as e:
        console.print(f"[bold yellow]Error while saving update:[/] [yellow]{str(e)}[/]")
        return False
    return True


def extract_update_file(release_info: ReleaseInfo) -> bool:
    try:
        with ZipFile(get_base_path() / release_info.download_filename) as zip:
            install(get_base_path(), zip, APP)
        return True
    except Exception as e:
        console.print(f"[bold yellow]Error while extracting update:[/] [yellow]{str(e)}[/]")
        return False


def run_updater(ignore_last_update: bool = False) -> None:
    last_update = get_last_update_check_datetime()
    if ignore_last_update or last_update is None or datetime.now().timestamp() - last_update.timestamp() > 86400:
        release_info = get_most_recent_release_on_github()
        if release_info is not None and release_info.tag_name != pokebot_version:
            console.print("\n[green bold]There is a new update available![/]\n")
            console.print(
                f"The most recent version is [cyan bold]{release_info.tag_name}[/], "
                f"released on [yellow]{str(release_info.created_at)}[/].\n"
            )
            if not is_interactive():
                # Nobody can answer (headless, or a service): just say so.
                console.print(
                    f"Not asking whether to download it (no one can answer here): {release_info.release_url}\n"
                )
                return
            response = input("Download now? [y/N] ")
            if response in ["y", "Y"]:
                if fetch_release_from_github(release_info) and extract_update_file(release_info):
                    console.print("\n[green]Update staged. The previous version is kept until startup succeeds.[/]")
                    console.print("[green bold]Restart the bot to apply.[/]")
                    sys.exit(0)
            else:
                console.print("\n[yellow]Ignoring update.[/] Will ask again tomorrow.")
                console.print(
                    f"If you change your mind, you can manually download the update here: {release_info.release_url}\n"
                )
        elif ignore_last_update:
            console.print("No newer version found.")


if __name__ == "__main__":
    run_updater(ignore_last_update=True)
