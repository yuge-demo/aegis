# Project Onboarding Workflow

## Trigger
First adoption, missing project baseline, explicit re-baseline or confirmed material context drift.

## Procedure
1. Read the active Agent Runtime instructions and root AGENTS.md.
2. Inspect repository status and exact revision.
3. Read README, manifests, lockfiles, CI, source roots, tests and existing docs.
4. Detect languages, frameworks, runtimes, build systems and package managers.
5. Identify entry points, business modules, public interfaces and external systems.
6. Map declared dependencies separately from static imports and runtime calls.
7. Identify persistent entities and candidate data owners from code and confirmed requirements.
8. Inspect API/event contracts, migrations, deployment and security boundaries.
9. Select only relevant Technology Profiles.
10. Generate project instance from templates using evidence; do not invent facts or commands.
11. Establish a dated baseline and record exclusions, tool versions and unknowns.

## Outputs
- `.aegis/PROJECT.md`
- `.aegis/project-contract.yaml`
- `.aegis/project-context/technology-profile.yaml`
- `.aegis/architecture/module-map.md`
- `.aegis/architecture/dependency-map.md`
- relevant arc42 views
- initial architecture assessment

## Completion
All outputs are evidence-backed. Unknowns remain explicit. No automatic hard enforcement until baseline review.
