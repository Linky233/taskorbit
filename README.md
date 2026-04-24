# TaskOrbit

TaskOrbit is a small local dashboard for managing recurring game-related daily tasks.

It runs a Flask web panel, stores task definitions in `data/tasks.json`, and keeps runtime logs locally in `data/logs.json`.

## Features

- Run local Python scripts, executables, or custom shell commands from a web panel.
- Schedule tasks to run daily or weekly at a chosen time.
- Show the next scheduled run time and calendar-based run history.
- Mark leftover `running` logs as interrupted after the app restarts.
