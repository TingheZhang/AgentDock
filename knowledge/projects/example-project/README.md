---
title: example-project knowledge ownership
tags:
- agentdock
- example-project
- memory
permalink: agentdock-notes/projects/example-project/README
---

# Example project knowledge ownership

## Scope

Markdown notes under $PLATFORM_ROOT/memory/projects/example-project belong to
this example project. The project board displays notes according to the
knowledge mapping in the platform registry.

## Registry mapping

The platform registry is the single source for project-to-knowledge mapping.
An entry can map a notes subdirectory and optional wikis:

    {
      "name": "example-project",
      "ui_port": 6422,
      "knowledge": {
        "note_subdirs": ["projects/example-project"],
        "wikis": [],
        "panel": true
      }
    }

The board panel and the knowledge reader use the same project mapping. Use
the configured endpoint and verify the project identity in responses.

## Note placement

- Store notes below the configured notes root.
- Put new notes under the project's declared note_subdirs path.
- Notes not assigned to a project remain available in the unassigned area.
- Treat Markdown as the source of truth. Do not edit the search database directly.

## Wiki mapping

A project may map one or more wikis using the registry. A project with an empty
wikis list has no wiki attached.
