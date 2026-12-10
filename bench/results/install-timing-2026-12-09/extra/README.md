# Dec 9: the release checks behind docs/judge-path.md

Each log is the console of one check, run on the Debian 13 machine in `../debian13/machine.txt` on
2026-12-09 and 2026-12-10. Paths are shortened (`<checkout>`, `<python>`, `<uv folder>`, `<work>`, `<venv>`); the
check scripts (`proofs/...`) are not part of this repository. Lines from the machine's job queue ("waiting
for a free slot") are removed. Nothing else is changed.

| Log | What it checks |
| --- | --- |
| `uvx-local-index.log` | The wheel and sdist build, pass `twine check --strict` and have no relative links. Then, at version 0.1.0 from a package index on 127.0.0.1, in an empty `HOME` with only uv on `PATH`, `uvx --python 3.13` and `--python 3.11 edgewise demo` start and both MCP links answer the README's question; a second start each. |
| `uvx-python-3.15.log` | `uvx` with no `--python`, the same index and an empty `HOME`: uv downloads Python 3.15.2, finds no ONNX Runtime wheel for it and stops. |
| `hub-refused.log` | A local proxy answers 403 to huggingface.co and every `*.hf.co` host. `edgewise demo` prints its fallback line, fetches the five model files from a local copy of the GitHub release, checks each against its pin, and both links answer. |
| `hub-blackholed.log` | The same, with the Hub's connections accepted and never answered. |
| `codespace-simulated.log` | `.devcontainer/` without Docker: `setup.sh` in a new clone with a new `HOME`, then `serve.sh` with the Codespace variables set: the forwarded name gets 200, other names 421, another site's Origin 403; the public scoped link answers and finds nothing in LDR. |
| `install-claude-code.log` | With a demo running and a new, empty `HOME`, `edgewise install claude-code --url <the demo>` against the real Claude Code CLI (2.1.340): the time it takes, `claude mcp get` says Connected for both links, the hook prints the brief for a prompt that names QRY-49, a second install keeps one hook, `--remove` takes the links out. |
