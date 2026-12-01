# Edgewise

Least-privilege context for AI agents, on [Relate](https://github.com/relatedb/relate). An agent reaches data by walking typed relationships in a graph, one step at a time, only along the edges its grant allows. Every answer comes back with the path it rests on, and every step leaves a receipt.

Built for the Relate by Neo4j hackathon, starting Dec 1, 2026. Work in progress: the build spec is [docs/DESIGN.md](docs/DESIGN.md) and the schedule is [docs/PLAN.md](docs/PLAN.md).

## Develop

```
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

License: Apache-2.0.
