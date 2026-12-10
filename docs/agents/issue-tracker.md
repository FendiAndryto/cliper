# Issue Tracker Configuration

- **Provider**: Local Markdown
- **Master Index**: `docs/TICKETS.md`
- **Ticket Directory**: `docs/tickets/`
- **Naming Convention**: `<MILESTONE>-<NN>-<slug>.md` (e.g., `V1-01-project-bootstrap.md`, `V2-01-auto-broll-stock.md`)

## Status Values
- `backlog` — Planned for a future milestone (e.g., V2)
- `todo` — Ready to pick up in current milestone
- `in_progress` — Currently being implemented
- `review` — Implemented and awaiting user/code review
- `done` — Completed and verified

## Canonical Triage Labels
- `needs-triage`
- `needs-info`
- `ready-for-agent`
- `ready-for-human`
- `wontfix`

## Workflow Rules
1. Always update both the individual ticket file (`docs/tickets/<ID>.md`) and the summary table in `docs/TICKETS.md` when status changes.
2. Reference ticket IDs (e.g., `V1-01`) in commits, tests, and implementation notes.
