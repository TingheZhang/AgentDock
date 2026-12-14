# Project context utility

A deployment may provide a `project_context.py` utility that reads the active
project registry and reports a bounded map of project files and provenance.
This optional tool is not included in the portable skill package.

Before using it, locate it through the deployment's own operations guide or
PATH and read its `--help`. Follow that version's documented project selection
and output paths. Never invent a root argument or copy paths from another
machine. If the utility is absent, record that the automated context check is
unavailable and inspect the active registry and project instructions manually.

A manual map should distinguish the task/backlog directory, source checkout,
notes and Wiki roots, and generated code-graph data. Record the source and
date for inherited decisions. Do not follow symlinks or include credentials,
runtime state, large data, results, or restricted evaluation material.

A context snapshot is a scoped comparison aid. It does not establish task
ownership, scientific acceptance, deployment state, or completeness. Missing
baselines or inaccessible evidence remain unverified.
