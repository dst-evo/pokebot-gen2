#!/bin/sh
# Update the bot and its encounter dashboard on the Raspberry Pi:
#   pull the newest version, install the Python packages, (re)install both
#   systemd services from this folder and restart them.
# Run it as your normal user:   ./pi/update.sh
#
#   pokebot.service            the bot itself, headless (profile and mode are set in that file)
#   pokebot-dashboard.service  the encounter dashboard on 127.0.0.1:251 (behind the login portal)
#
# The bot needs libmgba-py in mgba/. There is no prebuilt one for ARM Linux:
# build it once with pi/build-libmgba.sh.
set -e

main() {
    dir=$(cd "$(dirname "$0")/.." && pwd)
    owner=$(stat -c %U "$dir")

    echo "Pulling newest version into $dir ..."
    git -C "$dir" pull --ff-only

    if [ ! -f "$dir/mgba/_pylib.abi3.so" ]; then
        echo "libmgba-py is missing in $dir/mgba. Build it first with pi/build-libmgba.sh." >&2
        exit 1
    fi

    # The bot imports Tk even when it runs headless.
    if ! python3 -c "import tkinter" 2>/dev/null; then
        echo "Installing Tk for Python ..."
        sudo apt-get install -y python3-tk
    fi

    if [ ! -x "$dir/.venv/bin/python" ]; then
        echo "Creating Python environment ..."
        python3 -m venv "$dir/.venv"
    fi
    echo "Installing Python packages ..."
    cd "$dir"
    .venv/bin/python - <<'EOF'
import subprocess, sys
import requirements
subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                       *requirements.required_modules])
# Tell pokebot.py the requirements are met, so it does not stop to ask on start-up.
with open(".last-requirements-check", "w") as file:
    file.write(requirements.get_requirements_hash())
EOF

    for service in pokebot pokebot-dashboard; do
        echo "Installing $service.service (user $owner) ..."
        sed -e "s|/home/pi/pokebot-gen2|$dir|g" -e "s|^User=.*|User=$owner|" "$dir/pi/$service.service" \
            | sudo tee "/etc/systemd/system/$service.service" >/dev/null
    done

    sudo systemctl daemon-reload
    for service in pokebot pokebot-dashboard; do
        sudo systemctl enable "$service" >/dev/null 2>&1
        sudo systemctl restart "$service"
    done
    sleep 5
    systemctl --no-pager --lines=5 status pokebot pokebot-dashboard || true
}

# wrapped in a function so the script is read completely before git replaces it
main "$@"
