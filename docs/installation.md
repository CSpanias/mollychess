# Installation

## Prerequisites

- Python 3.10 or later
- [uv](https://docs.astral.sh/uv/)
- A modern browser
- Internet access when refreshing Chess.com data

## Install with uv

```bash
uv tool install git+https://github.com/CSpanias/mollychess
mollychess --help
mollychess
```

Open the address printed in the terminal. Keep the command running while using the app and press `Ctrl+C` to stop it. If the command is not found, follow uv's guidance to add its tool bin directory to your path.

To update:

```bash
uv tool upgrade mollychess
```

## Development installation

```bash
git clone https://github.com/CSpanias/mollychess
cd mollychess
uv tool install .
mollychess
```

After changing source files, reinstall the local tool with `uv tool install --force .`.

## WSL

Run the tool inside WSL and open its printed local address from Windows. If your installation uses a custom uv tool bin directory, run the executable from that directory or add it to your WSL path.

## Options

```bash
mollychess --port 8765 --data-dir YOUR_DATA_DIRECTORY
```

The default port is `8765`. By default, data is stored under `~/.mollychess`. Stop the old app before launching MollyChess. If the new default file does not exist, the app copies the previous `~/.woodpecker-tracker/tracker.json` there on first launch and leaves the original in place. If both files already exist, the new file is used unchanged. Avoid using the old app afterward to prevent the copies diverging. A custom data directory is not migrated; continue using the same `--data-dir` each time.

## Documentation and tests

From a checkout:

```bash
uv run --extra docs mkdocs serve
uv run --extra docs mkdocs build --strict
uv run python -m unittest discover -s tests
```
