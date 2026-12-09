#!/bin/sh
# Update the encounter dashboard on the Raspberry Pi:
#   pull the newest version, install the Python packages it needs,
#   (re)install the systemd service from this folder and restart it.
# Run it as your normal user:   ./pi/update.sh
#
# Only the dashboard runs on the Pi. It reads profiles/<profile>/stats.db, which
# pi/push_stats.py copies over from the PC that runs the bot.
set -e

main() {
    dir=$(cd "$(dirname "$0")/.." && pwd)
    owner=$(stat -c %U "$dir")
    unit=/etc/systemd/system/pokebot-dashboard.service

    echo "Pulling newest version into $dir ..."
    git -C "$dir" pull --ff-only

    if [ ! -x "$dir/.venv/bin/python" ]; then
        echo "Creating Python environment ..."
        python3 -m venv "$dir/.venv"
    fi
    echo "Installing Python packages ..."
    "$dir/.venv/bin/pip" install --quiet --disable-pip-version-check \
        "aiohttp~=3.13" "confz~=2.1" "numpy>=2.4,<2.6" "ruamel.yaml~=0.19.1" \
        "rich~=15.0" "PyYAML~=6.0" "Pillow~=12.0" "cffi~=2.0"

    echo "Installing service (user $owner) ..."
    sed -e "s|/home/pi/pokebot-gen2|$dir|g" -e "s|^User=.*|User=$owner|" "$dir/pi/pokebot-dashboard.service" \
        | sudo tee "$unit" >/dev/null

    sudo systemctl daemon-reload
    sudo systemctl enable pokebot-dashboard >/dev/null 2>&1
    sudo systemctl restart pokebot-dashboard
    sleep 3
    systemctl --no-pager --lines=5 status pokebot-dashboard || true
}

# wrapped in a function so the script is read completely before git replaces it
main "$@"
