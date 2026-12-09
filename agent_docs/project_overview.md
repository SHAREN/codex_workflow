# Project Overview

## Purpose

This `SHAREN/codex_workflow` fork carries corrected route and role definitions
and adds hourly auditing of all verified local Codex activity, including
ordinary subagents. The configured service thread and its descendant lineage
are excluded.

## Scope

The repository contains Light, Medium, and Heavy route policy, worker roles,
the lifecycle runtime, the preserved Mergify-backed merge-task adapter, a
general activity audit, and the separate Heavy-deployment monitor. Version
`1.2.4-sharen.3` remains retained; `.4` is the built and verified package.

## Architecture

Route documents and worker TOMLs define shipped behavior. A native Luna scout
runs the activity audit hourly across verified user and independent
agent-created roots and their verified subagents. The audit uses stable
pending, claim, and acknowledge states; its service lineage is excluded. The
separate workflow monitor remains limited to exact Heavy deployment markers
and confirmed checkpoint evidence. See `project_structure.md` for boundaries.

## Main Workflows

Codex selects a route and uses `agent_docs/` for project context. The activity
audit reports newly observed local activity. The merge-task adapter uses
GitHub and compatible Mergify observer evidence.

## Major Decisions

A genuine timed audit report was reviewed by Hydrogen Low and acknowledged,
though its coverage was incomplete. Guard-script compatibility is deployed,
but a fresh exact worker has not produced a native receipt confirming
automatic hook operation. Assess live behavior from a fresh post-activation
evidence horizon.
