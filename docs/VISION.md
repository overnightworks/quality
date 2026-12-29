# quality vision

## What quality is

quality is the quality gate of a fleet of repositories. It judges each repository against the fleet's shared rules for
structure, size, duplication, architecture boundaries, secrets, dependency risks and automation, and it judges every
change before it lands, failing closed, so no rule loosens unseen. The operator decides every exception, a repository's
head its import rules. Every project releases on the same checked path: the check first, then the project's own build,
then the release. Where an established tool already does a job, quality runs it instead of rebuilding it, and it builds
only what no tool does; the scans of markup the fleet's languages standard assigns to it are ones quality owns because
no tool the fleet runs does them. Every repository is judged by the newest rules within a fixed time of their release;
until then it takes a new release when it chooses. Its commands say in plain words what they do, and it asks for little
upkeep.

quality owns and judges the fleet's shared naming rule, written in [naming.md](naming.md).

quality owns and judges the fleet's shared proof and CI-time standard, written in [proof.md](proof.md).

quality also owns the one value boundary around its pinned secret scanner for a fleet tool that hands it files.

quality also finds functions and data shapes that do the same job in several repositories, so that a fleet reuses code
instead of writing it again. It is a lookup: it reports, judges nothing and turns no gate red. It is no scanner of a
specialist field: no tool the fleet runs compares the job of code across repositories.

## Who uses it today

- Engineers, who check their repository before they push.
- The operator, who decides the rare exceptions.
- Every repository of the fleet, whose changes and releases it judges.
- overnightworks/marketplace's reviewers, planners, builders and audits, who run `quality twins` as text, so a change to
  its commands or its text is asked of marketplace before it lands.
- overnightworks/marketplace, which agreed the row form of `quality secrets` for its `/pc-security` skill: a row names a file
  by its position, so a change to that form is asked of marketplace before it lands.
- overnightworks/marketplace's lane relay, which reads three phrases in the verdict's red closing line:
  `N undeclared loosening(s)` and `N declaration(s) unmatched` (VERDICT-33), and `only declared loosenings`
  (VERDICT-63). A change to one of them is asked of marketplace before it lands.

## Deliberate non-goals

- No specialist scanner of its own, except the scans the fleet's languages standard assigns to it.
- No installer of its own.
