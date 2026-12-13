# Code Design Standards

## Principles
- Design for clear responsibility, high cohesion and low unnecessary coupling.
- Prefer the smallest complete design that satisfies requirements and quality attributes.
- Patterns are tools, not goals. Do not introduce them without a demonstrated problem.

## Responsibility and cohesion
- Every module/class/function has a coherent responsibility.
- Every business rule and persistent data set has an identifiable owner.
- Keep code that changes for the same business reason together.
- Do not turn shared/common/utils into an unowned business-logic dumping ground.
- Do not split cohesive modules solely to satisfy line-count limits.

## Coupling and dependency
- Dependencies are explicit and intentional.
- Cross-module calls use declared public contracts, not private implementation details.
- Avoid circular business-module dependencies; document legacy exceptions.
- Respect data ownership; no silent direct writes to another module's private persistence model.
- Inspect each new dependency edge and its change-propagation effect.

## DRY and duplication
DRY means one authoritative representation of business knowledge, not zero repeated syntax.
Before extracting code, compare semantics, invariants and reasons to change.
Do not merge similar-looking but independent domain rules.
Do not copy an existing business rule without a documented reason.

## Reuse Before Create
Before adding any private helper method or utility class, search for an existing
equivalent first (name and signature, across modules), then decide: reuse the
existing one, sink it into a shared utility owner, or create new with a stated
reason why the first two fail.
The quality checker reports a DUPLICATE_HELPER signal when the same private
method signature (name and arity) appears in more than one class. Treat it as
a review prompt for reuse, not a mechanical merge order: similar-looking but
independent domain rules stay separate (see DRY above).

## Abstraction and wrappers
Before adding Service, Helper, Factory, Adapter, Facade, Wrapper, Hook, Manager or Registry, state its responsibility.
Valid reasons: policy, validation, transformation, external isolation, stable contract, lifecycle/resource management,
transaction boundary, meaningful test seam, security or observability.
Avoid pass-through wrappers, duplicate service layers, speculative frameworks and abstractions for one unproven use case.

## Data/API
Define data ownership and trust boundaries. Validate at boundaries. Treat public APIs and persisted formats as compatibility concerns.
Make important state transitions explicit. Avoid leaking internal persistence models as public contracts.

## Errors and observability
Handle errors where meaningful action can be taken. Preserve context. Distinguish business outcomes from infrastructure failures.
Retry non-idempotent operations only with an idempotency strategy. Never log secrets.

## Testability and complexity
Use explicit dependencies and deterministic tests. Review cognitive complexity, dependency fan-in/fan-out, hidden state,
data transformation hops, modules touched per change and test setup complexity.
No universal line-count or method-count limit is imposed.

## Refactoring
Preserve external behavior unless change is intended. Establish baseline before broad refactor.
Refactor incrementally. Inspect callers, dynamic references, config and persisted data before deleting code.


## Review checklist
- Does each abstraction add policy, validation, transformation, isolation, lifecycle management,
  transaction boundary, observability, security or a stable contract?
- Are similar implementations truly the same business rule, or only syntactically similar?
- Does the change localize future modifications or increase change propagation?
- Are dependencies explicit and directed toward stable contracts?
- Is the smallest complete design used?
