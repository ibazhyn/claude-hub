# Status board

One file per work chain, `control/board/<CHAIN>.md`, owned and overwritten by the chain's current main
session (format: `tools/board.py` docstring). A status session reads the whole board with
`python tools/board.py` instead of receiving progress messages. The `*.md` files here are runtime state and
are gitignored; only this README ships.
