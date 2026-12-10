# Project Progress

## Direct Codex provider mode — 2026-12-10

The owner temporarily disabled Hydrogen. The installed routing CLI now selects
native Terra without a provider attempt or fabricated failure receipt. Built-in
OpenAI is already selected in both user and managed Codex settings; no load
balancer is used. A read-only probe of the installed Desktop runtime advertised
Terra 6.1, and the installed routing check selected it with `disabled_by_user`.
The focused 29-test acceptance gate passed, including retention of the user's
switch during update and exclusion of that setting from release archives.


## Goal

Unify Forkflow delegation and the two-stage hourly audit of Codex activity.

## Overall Progress

The release candidate builds on the published Mergify adapter. A real Codex
service thread ran a native Luna child and submitted a successful Hydrogen
High request after reviewing an isolated synthetic stall. The router rejected
Terra fallback on that successful receipt. Terra and Sol paths passed as
local test scenarios.

## Current Position

The first candidate, `1.2.4-sharen.3`, packages Workflow supervision. The
`1.2.4-sharen.4` candidate extends it with activity across ordinary Codex
threads and their worker lineage. The collector passed 12 focused tests
including stable review claims, duplicate suppression, token accounting,
and exclusion of the service's own activity. A timed run in the hourly
service thread read a changed batch, called Hydrogen Low, and acknowledged
the result. It reported incomplete input coverage. The steady schedule is
hourly.

## Next Milestone

Keep a real timed audit distinct from a real checkpoint crossing in working
threads. The guard's installed definitions are trusted, and its latest smoke
produced no exact-turn receipt. Confirm delivery separately before reporting
automatic enforcement. Publish through the fork's release process when
approved.
