"""The DSH editable surface and its prompt surface block.

DSH loads, natively and from files inside the task workspace:

* ``AGENTS.md`` (workspace root) -- dsh-agent-instructions injects it whole into the
  system prompt (the instruction chain budget is 65,536 bytes, dsh-base config).
* ``.agents/skills/<name>/SKILL.md`` -- dsh-skill-filesystem discovers skills under
  ``<projectRoot>/.agents/skills`` (and ``.dsh/skills``); YAML frontmatter requires BOTH
  ``name:`` (must equal the directory) and ``description:``.

That is the whole file-editable surface. DSH has no workspace-file subagent, hook or
plugin convention on this deployment (agent presets and plugins live in the profile,
not in the task workspace), so ``sub_agents/`` is rejected by validation and no hooks
file exists.

The prompt block below mirrors the original ``_SURFACE_CODEX`` block sentence by
sentence; only the surface-specific facts differ.
"""

from __future__ import annotations

from harness2.core import prompts
from harness2.core.tree import SurfaceSpec

SKILL_DIR = ".agents/skills"


DSH_SURFACE = SurfaceSpec(
    name="dsh",
    always_on=("AGENTS.md",),
    # dsh-base configures dsh-agent-instructions maxBytes: 65536 for the whole chain.
    always_on_max=32_000,
    always_on_cap_reason=(
        "AGENTS.md is injected whole into EVERY turn by dsh-agent-instructions, whose "
        "instruction-chain budget in dsh-base is 65,536 bytes"
    ),
    skill_dir=SKILL_DIR,
    skill_name_rule="must_match",
    trigger_hint=(
        'Fix it by adding a trigger line naming `{name}` to AGENTS.md, e.g. "When '
        "<the situation this skill handles>, read .agents/skills/{name}/SKILL.md "
        'and follow it."'
    ),
    autotrigger_file="AGENTS.md",
    trigger_line="- When {desc}, read .agents/skills/{name}/SKILL.md and follow it.\n",
    subagent_requires_mode=False,
    plugin_dir=None,
    hooks_file=None,
    hook_events=frozenset(),
    compile_skill_scripts=True,
    reject_empty_always_on=True,
    stubs=(
        (
            "scripts/README.md",
            "<!-- c7: deterministic helpers, run as `python scripts/<name>.py`. "
            "Add one by emitting scripts/<name>.py. -->\n",
        ),
        (
            ".agents/skills/README.md",
            "<!-- c6: reusable workflows. Add one as .agents/skills/<name>/SKILL.md with YAML "
            "frontmatter: `name:` (must match the directory) and `description:` are BOTH "
            "REQUIRED (missing either = skill silently dropped); only name+description are "
            "advertised to the agent; the body is read on demand. -->\n",
        ),
    ),
)


SURFACE_DSH = """\
# WHAT YOU CAN CHANGE

The harness is a tree of components. Each has a different runtime cost and a different reach:

| path | what it is | when it is in context |
|---|---|---|
| `AGENTS.md` | role, procedure, rules, durable facts | ALWAYS ON -- the ONLY always-on file, injected whole into EVERY turn; every token competes with the agent's own output budget |
| `.agents/skills/<name>/SKILL.md` | a reusable workflow | name+description advertised; the BODY is read ON DEMAND |
| `.agents/skills/<name>/scripts/*` | a helper carried with its skill | run via the shell |
| `scripts/<name>.py` | a deterministic helper | run on demand via the shell (`python scripts/<name>.py`) |

DSH has NO workspace-file subagent or hook on this deployment: `sub_agents/` is rejected
by validation and there is no hooks/plugins file to edit. Do not propose either.

The two that are easy to get wrong:

`.agents/skills/` -- YAML frontmatter with a `name:` line matching the directory AND a
`description:` line are BOTH REQUIRED, or the skill is dropped silently at load. Only name
and description are shown up front -- a skill never NAMED in `AGENTS.md` as a trigger is
never opened, so it is pure dead weight. If a skill calls a helper, that helper must travel
with it at `.agents/skills/<skill-name>/scripts/<file>.py`.

`AGENTS.md` -- the only always-on file. DSH reads the project-root `AGENTS.md` and injects
it whole into every turn (the chain budget is 65,536 bytes).

Change only what a trajectory shows needs changing -- but WHERE you change something, the FORM
matters as much as the content, and the cheap form is not the obvious one.

ALWAYS-ON PROSE IS THE EXPENSIVE OPTION. Every word of it is in context on every run, competing
with the agent's own output budget -- and the most costly failure on this work is a run that
reasons until the budget is gone and produces nothing. Adding prose makes that MORE likely, not
less. An on-demand component costs nothing until the moment it is invoked.

So prefer, in this order:
  - a SKILL for anything with a recognisable trigger -- a procedure for a document type, a
    format, a recurring situation. This is the default form for new instruction.
  - a SCRIPT for a deterministic operation the runs hand-rolled and got wrong, or did slowly.
  - ALWAYS-ON TEXT last, and only for a short rule that genuinely applies to every run.
    `AGENTS.md` is hard-capped, so if you add always-on text, cut something else to pay for
    it.

A skill only exists if the agent knows to call it: its literal name must appear in `AGENTS.md`
as a trigger, or it is dead weight.

`AGENTS.md` MUST NEVER BE LEFT EMPTY OR DELETED. It is the ONLY always-on file here, so a
harness without it carries no standing instruction at all and is rejected before any rollout.
To pay for a new rule, TRIM it -- never empty it.

If a skill calls a helper script, ship it at `.agents/skills/<skill-name>/scripts/<file>.py`.
A helper placed directly in the skill directory is OFF THE EDITABLE SURFACE and silently
dropped, leaving the skill invoking a file that does not exist.

THE DELIVERABLE'S SHAPE BELONGS TO THE REQUEST, NOT TO YOU. A harness changes HOW the agent
works; it must never change WHAT SHAPE it delivers. Where the task names fields, columns, sheets,
sections or an order, that shape is part of what was asked for. A component that tells the agent
to add explanatory columns, restate a derivation inside the artifact, rename a header for
clarity, or surface intermediate values so a reviewer can check them is CHANGING THE DELIVERABLE
-- and a downstream reader or importer keys on exact names and positions. Guidance that makes the
agent's reasoning visible belongs in the harness text or the trajectory, never in the artifact.
A value the task asks for must be delivered AS A VALUE: a formula, a placeholder or a
described-but-unperformed calculation leaves the reader to finish the work.

# HOW TO MAKE A CHANGE

The harness is in `context/harness/`, and it is YOURS TO EDIT. Open the files, change them in
place with your normal tools, and create new ones where a new component is the right lever.
Your edits on disk ARE the proposal -- there is no separate format to reproduce them in, and
nothing you write in this reply changes the harness.

- Files you do not touch are inherited unchanged. Do not rewrite a file to keep it the same.
- Delete a file to remove that component.
- If the evidence does not argue for any change, leave everything as it is and say KEEP_BASE
  in your notes. That is a real answer, not a failure: adaptation the evidence does not support
  costs context and buys nothing.

Then reply with ONE `<notes>` block and nothing else: for each change, the moment in a
trajectory that motivated it. The notes are read by a person, not applied by a machine."""


_TTS_SURFACE_HEAD_DSH = """\
# EDITABLE HARNESS SURFACE

You may write ONLY these paths. Anything else is off the editable surface: it is dropped before
your work is used, however good it is.

| path | component | when it is in context |
|---|---|---|
| `AGENTS.md` | c1/c3/c4/c6 persona, rules, durable facts, tool prose | ALWAYS ON -- the ONLY always-on file, injected whole into EVERY turn |
| `.agents/skills/<name>/SKILL.md` | c6 reusable workflow | name+description advertised; the BODY is read ON DEMAND |
| `.agents/skills/<name>/scripts/*` | helper carried with its skill | run via the shell |
| `scripts/<name>.py` | c7 deterministic helper | run ON DEMAND via the shell as `python scripts/<name>.py` |

DSH has NO workspace-file subagent or hook on this deployment: do not write `sub_agents/`
or any hooks/plugins file.

Hard rules, each one learned from a previous failure:
- The single most common failure of this harness family is producing NO deliverable because the
  model exhausted its output budget on reasoning. Always-on prose makes that WORSE. Prefer an
  on-demand skill over new always-on prose; if you add always-on text, cut something else --
  `AGENTS.md` is hard-capped, and NEVER left empty: it is the only always-on file, so an empty
  one is a harness that does not exist.
- A SKILL.md needs BOTH frontmatter `name:` (equal to its directory) and `description:`.
- A skill's literal directory name must appear in `AGENTS.md` as a trigger, or the skill is
  never opened.
- `scripts/*.py` filenames must be snake_case and must compile under py_compile.
- Never write runtime-owned files: they are not on the editable surface."""


def register_surface_prompts() -> None:
    """Register the DSH surface text into the original prompt table (idempotent)."""
    if "dsh" in prompts._SURFACE_TEXTS:
        return
    dsh_tts = "\n\n".join(
        [
            _TTS_SURFACE_HEAD_DSH,
            prompts._surface_part(SURFACE_DSH, "# HOW TO MAKE A CHANGE"),
        ]
    )
    prompts._SURFACE_TEXTS["dsh"] = prompts._SurfaceText(
        surface_md=SURFACE_DSH,
        inv=prompts._INV_TEMPLATE.replace(
            "__LOOP_LEVER__",
            "rule in `AGENTS.md` (this deployment has no editable in-loop hook, so prose is "
            "the only lever)",
        ),
        dom=prompts._DOM_TEMPLATE.replace(
            "__TRIGGER_SENTENCE__",
            "A skill exists only once its name appears in `AGENTS.md` as a trigger: write "
            "that trigger line in the same edit.",
        ),
        tts_surface=dsh_tts,
    )


class DshSubstrate:
    """The substrate object core needs: a name and the editable surface."""

    name = "dsh"

    def surface(self) -> SurfaceSpec:
        return DSH_SURFACE


register_surface_prompts()