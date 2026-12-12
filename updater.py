import sys
from dataclasses import dataclass
from datetime import datetime
from urllib import request
from urllib.error import URLError
from zipfile import ZipFile

import requests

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

    # Only a release that ships a bot zip can be installed: a release with just GitHub's own
    # source archives (or some other file) is not something we can safely extract over the bot.
    zip_assets = [
        asset
        for asset in data.get("assets", [])
        if str(asset.get("name", "")).lower().endswith(".zip") and "browser_download_url" in asset
    ]
    if "html_url" not in data or "tag_name" not in data or len(zip_assets) == 0:
        return None

    return ReleaseInfo(
        tag_name=data["tag_name"],
        release_url=data["html_url"],
        download_url=zip_assets[0]["browser_download_url"],
        download_filename=zip_assets[0]["name"],
        created_at=created_at,
    )


def fetch_release_from_github(release_info: ReleaseInfo) -> bool:
    try:
        request.urlretrieve(release_info.download_url, get_base_path() / release_info.download_filename)
        return True
    except URLError as e:
        console.print(f"[bold yellow]Error while downloading update:[/] [yellow]{str(e)}[/]")
        return False


def extract_update_file(release_info: ReleaseInfo) -> bool:
    try:
        with ZipFile(get_base_path() / release_info.download_filename) as zip:
            zip.extractall(path=get_base_path())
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
                    console.print("\n[green]Update successful![/]")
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
