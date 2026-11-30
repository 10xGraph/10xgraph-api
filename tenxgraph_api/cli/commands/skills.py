"""Skills command implementation."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from tenxgraph_api.cli.commands import BaseCommand
from tenxgraph_api.cli.constants import CLI_VERSION
from tenxgraph_api.cli.core.prompts import Choice
from tenxgraph_api.cli.exceptions import FileOperationError, ValidationError


_MANIFEST_FILENAME = ".10xgraph-skill.json"

# A "block" artifact is our section of a file the user owns (CLAUDE.md, AGENTS.md). Only the
# text between these markers is ours; everything outside them is left byte for byte.
BLOCK_START = b"<!-- 10xgraph:start -->"
BLOCK_END = b"<!-- 10xgraph:end -->"


@dataclass(frozen=True, slots=True)
class _InstallArtifact:
    """Describes one file or folder installed for an agent."""

    kind: Literal["folder", "file", "block"]
    install_relpath: str
    source_relpath: str
    manifest: bool = False
    # Filled into a block template's ``{skill_path}``.
    skill_path: str = ""
    # A file generated from the block template (plus ``frontmatter``) instead of copied.
    rendered: bool = False
    frontmatter: str = ""


@dataclass(frozen=True, slots=True)
class _AgentTarget:
    """Describes how the bundled skill is materialised for one agent."""

    name: str
    artifacts: tuple[_InstallArtifact, ...]

    @property
    def kind(self) -> str:
        return "+".join(dict.fromkeys(artifact.kind for artifact in self.artifacts))

    @property
    def owned(self) -> tuple[_InstallArtifact, ...]:
        """Artifacts that are ours whole; a block lives in a file the user owns."""
        return tuple(a for a in self.artifacts if a.kind != "block")

    @property
    def blocks(self) -> tuple[_InstallArtifact, ...]:
        return tuple(a for a in self.artifacts if a.kind == "block")


# Every agent gets the same spec-conformant skill folder (SKILL.md + references/);
# the SKILL.md uses paths relative to the skill directory, so one copy works in
# any install location.
_SKILL_SOURCE = "10xgraph"
_BLOCK_SOURCE = "blocks/10xgraph.block.md"
_TEMPLATES_ROOT = Path(__file__).resolve().parents[1] / "templates" / "skills"
# Shown in place of the skill path before any skill is installed (`10xgraph init`).
_NO_SKILL = (
    "not installed yet; run `10xgraph skills --agent claude|codex|github|standard` to install it"
)
_COPILOT_FRONTMATTER = '---\napplyTo: "**"\n---\n\n'
# A CLAUDE.md that is exactly this line imports AGENTS.md.
CLAUDE_IMPORT = "@AGENTS.md"


def block_body(skill_path: str = "") -> str:
    """The 10xGraph rules, with the skill path filled in (or the install hint when empty)."""
    text = (_TEMPLATES_ROOT / _BLOCK_SOURCE).read_text(encoding="utf-8")
    return text.strip("\n").replace("{skill_path}", skill_path or _NO_SKILL)


def render_block(skill_path: str = "") -> bytes:
    """The rules between the start and end markers: the one text every agent file carries."""
    return BLOCK_START + b"\n" + block_body(skill_path).encode("utf-8") + b"\n" + BLOCK_END


_TARGETS: tuple[_AgentTarget, ...] = (
    _AgentTarget(
        name="Codex",
        artifacts=(
            _InstallArtifact(
                kind="folder",
                install_relpath=".agents/skills/10xgraph",
                source_relpath=_SKILL_SOURCE,
                manifest=True,
            ),
            # Codex reads AGENTS.md at the project root on every session.
            _InstallArtifact(
                kind="block",
                install_relpath="AGENTS.md",
                source_relpath=_BLOCK_SOURCE,
                skill_path=".agents/skills/10xgraph",
            ),
        ),
    ),
    _AgentTarget(
        name="Claude",
        artifacts=(
            _InstallArtifact(
                kind="folder",
                install_relpath=".claude/skills/10xgraph",
                source_relpath=_SKILL_SOURCE,
                manifest=True,
            ),
            # Skills load on demand; CLAUDE.md is always loaded, so it says to load the skill.
            _InstallArtifact(
                kind="block",
                install_relpath="CLAUDE.md",
                source_relpath=_BLOCK_SOURCE,
                skill_path=".claude/skills/10xgraph",
            ),
        ),
    ),
    _AgentTarget(
        name="GitHub",
        artifacts=(
            _InstallArtifact(
                kind="file",
                install_relpath=".github/instructions/10xgraph.instructions.md",
                source_relpath=_BLOCK_SOURCE,
                skill_path=".github/skills/10xgraph",
                rendered=True,
                frontmatter=_COPILOT_FRONTMATTER,
            ),
            _InstallArtifact(
                kind="folder",
                install_relpath=".github/skills/10xgraph",
                source_relpath=_SKILL_SOURCE,
                manifest=True,
            ),
        ),
    ),
)

# The open standard (AGENTS.md + .agents/skills/) is exactly what Codex reads, so the target
# reuses Codex's artifacts; only the name (and the end note) differ.
_STANDARD = replace(_TARGETS[0], name="Standard")
# `--all` and the interactive menu skip it: Codex already installs the same files.
_MENU_TARGETS: tuple[_AgentTarget, ...] = _TARGETS
_TARGETS = (*_TARGETS, _STANDARD)

_AGENT_LOOKUP: dict[str, _AgentTarget] = {
    **{t.name.lower(): t for t in _TARGETS},
    "1": _TARGETS[0],
    "2": _TARGETS[1],
    "3": _TARGETS[2],
    "4": _STANDARD,
}


class SkillsCommand(BaseCommand):
    """Install bundled 10xGraph skills, or validate skills against the spec."""

    def execute(
        self,
        agent: str | None = None,
        path: str = ".",
        force: bool = False,
        all_agents: bool = False,
        list_agents: bool = False,
        validate_paths: list[str] | None = None,
        **kwargs: Any,
    ) -> int:
        """Execute the skills command.

        Args:
            agent: Target agent name or menu number.
            path: Project directory where the agent skill should be installed.
            force: Overwrite an existing installation.
            all_agents: Install for every supported agent.
            list_agents: Print supported agents and exit.
            validate_paths: Skill directories (or folders of skills) to validate
                against the Agent Skills specification instead of installing.
            **kwargs: Additional arguments.

        Returns:
            Exit code.
        """
        if validate_paths:
            return self._run_validate(validate_paths)
        return self._run_install(
            agent, path, force=force, all_agents=all_agents, list_agents=list_agents
        )

    def _run_validate(self, validate_paths: list[str]) -> int:
        try:
            self.output.command_header(
                "skills",
                "Validate skills against the Agent Skills specification (agentskills.io).",
                color="magenta",
            )
            return self._validate(validate_paths)
        except ValidationError as e:
            return self.handle_error(e)

    def _run_install(
        self,
        agent: str | None,
        path: str,
        *,
        force: bool,
        all_agents: bool,
        list_agents: bool,
    ) -> int:
        try:
            self.output.command_header(
                "skills",
                "Install the 10xGraph skill and project instructions for coding agents.",
                color="magenta",
            )

            if list_agents:
                self._print_agents()
                return 0

            if all_agents and agent:
                raise ValidationError("--all cannot be combined with --agent.", field="agent")

            templates_root = self._templates_root()
            project_root = self._safe_project_root(path)

            if all_agents:
                targets: tuple[_AgentTarget, ...] = _MENU_TARGETS
            elif agent:
                targets = (self._normalize_agent(agent),)
            else:
                selected = self._choose_agents(project_root)
                if selected is None:
                    self.output.info("Cancelled.", emoji=False)
                    return 0
                targets = selected

            force = force or self._confirm_overwrite(project_root, targets, force=force)
            return self._install_targets(
                templates_root,
                project_root,
                targets,
                force=force,
                # Naming one agent is a request for that agent specifically, so a
                # collision is an error. A set the user did not enumerate — --all,
                # or a multi-select — skips what is already there instead.
                strict=bool(agent),
            )

        except (FileOperationError, ValidationError) as e:
            return self.handle_error(e)
        except OSError as e:
            file_error = FileOperationError(f"Failed to install 10xGraph skills: {e}")
            file_error.__cause__ = e
            return self.handle_error(file_error)

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def _validate(self, paths: list[str]) -> int:
        """Validate each skill found under *paths*. Returns 1 if any is invalid."""
        try:
            # Not in any released core yet (<= 0.9.2); the ImportError branch covers that.
            from tenxgraph.core.skills import validate_skill  # type: ignore[attr-defined]
            from tenxgraph.core.skills.loader import (  # type: ignore[attr-defined]
                iter_skill_dirs,
            )
        except ImportError as exc:
            raise ValidationError(
                "Skill validation needs a 10xgraph release that ships "
                "tenxgraph.core.skills.validate_skill. Upgrade 10xgraph.",
                field="validate",
            ) from exc

        rows: list[list[str]] = []
        invalid = 0
        checked = 0
        for raw_path in paths:
            skill_dirs = iter_skill_dirs(raw_path)
            if not skill_dirs:
                self.output.error(
                    f"No skill found at {raw_path}: expected a SKILL.md in it or in its "
                    "subdirectories."
                )
                invalid += 1
                continue

            for skill_dir in skill_dirs:
                checked += 1
                issues = validate_skill(skill_dir)
                errors = [issue for issue in issues if issue.level == "error"]
                warnings = [issue for issue in issues if issue.level == "warning"]
                for issue in errors:
                    self.output.error(f"{skill_dir.name}: {issue.message}")
                for issue in warnings:
                    self.output.warning(f"{skill_dir.name}: {issue.message}")
                if errors:
                    invalid += 1
                status = "invalid" if errors else "valid with warnings" if warnings else "valid"
                rows.append([str(skill_dir), status, str(len(errors)), str(len(warnings))])

        if rows:
            self.output.print_table(
                ["Skill", "Status", "Errors", "Warnings"], rows, title="Agent Skills validation"
            )
        if invalid:
            self.output.error(f"{invalid} skill(s) failed validation.")
            return 1
        self.output.success(f"{checked} skill(s) conform to the Agent Skills specification.")
        return 0

    # ------------------------------------------------------------------
    # Selection
    # ------------------------------------------------------------------

    def _choose_agents(self, project_root: Path) -> tuple[_AgentTarget, ...] | None:
        """Offer a space-to-toggle list of agents. Returns None if cancelled."""
        prompts = self.output.prompts()
        prompts.require_interactive(
            field="agent",
            alternatives="Pass --agent codex|claude|github|standard, or --all.",
        )

        choices = [
            Choice(
                value=target.name,
                title=target.name,
                description=self._choice_description(project_root, target),
                # Pre-check what is already installed, so confirming without
                # touching anything reinstalls exactly what is already there.
                checked=bool(self._existing_paths(project_root, target)),
            )
            for target in _MENU_TARGETS
        ]
        names = prompts.checkbox(
            "Which agents should get the 10xGraph skill?",
            choices,
            validate=lambda selected: bool(selected) or "Select at least one agent.",
        )
        if names is None:
            return None
        return tuple(_AGENT_LOOKUP[name.lower()] for name in names)

    def _choice_description(self, project_root: Path, target: _AgentTarget) -> str:
        install_root = target.artifacts[0].install_relpath
        if self._existing_paths(project_root, target):
            return f"{install_root}  (installed)"
        return install_root

    @staticmethod
    def _existing_paths(project_root: Path, target: _AgentTarget) -> list[Path]:
        """Installed files and folders that a reinstall would replace (never a block's file)."""
        return [
            project_root / artifact.install_relpath
            for artifact in target.owned
            if (project_root / artifact.install_relpath).exists()
        ]

    def _confirm_overwrite(
        self,
        project_root: Path,
        targets: tuple[_AgentTarget, ...],
        *,
        force: bool,
    ) -> bool:
        """Offer to overwrite in place of failing, when a human is present."""
        if force:
            return False
        occupied = [t.name for t in targets if self._existing_paths(project_root, t)]
        if not occupied:
            return False

        prompts = self.output.prompts()
        if not prompts.interactive:
            # Non-interactive callers keep the previous contract: refuse and
            # point at --force rather than silently replacing files.
            return False
        return bool(
            prompts.confirm(
                f"Overwrite the existing install for {', '.join(occupied)}?",
                default=True,
            )
        )

    # ------------------------------------------------------------------
    # Installation
    # ------------------------------------------------------------------

    def _install_targets(
        self,
        templates_root: Path,
        project_root: Path,
        targets: tuple[_AgentTarget, ...],
        *,
        force: bool,
        strict: bool,
    ) -> int:
        installed: list[str] = []
        skipped: list[str] = []
        failed: list[str] = []

        timeline = self.output.timeline(
            "Installing 10xGraph skills",
            steps=tuple((target.name.lower(), f"{target.name} skill") for target in targets),
        )
        with timeline:
            for target in targets:
                with timeline.step(target.name.lower()) as step:
                    existing = self._existing_paths(project_root, target)
                    if existing and not force:
                        if strict:
                            paths = ", ".join(str(dest) for dest in existing)
                            raise FileOperationError(
                                f"Skill already installed at {paths}. Use --force to overwrite.",
                                file_path=str(existing[0]),
                            )
                        step.skip("already installed — pass --force to overwrite")
                        skipped.append(target.name)
                        continue
                    try:
                        written = self._install_one(
                            templates_root, project_root, target, force=force
                        )
                    except (FileOperationError, OSError, UnicodeError) as exc:
                        # Record and continue: one unwritable target should not
                        # cancel the agents the user also asked for.
                        self.logger.error("Install failed for %s: %s", target.name, exc)
                        failed.append(f"{target.name}: {exc}")
                        step.fail(str(exc))
                        continue
                    installed.append(target.name)
                    step.detail(written[0])

        for target in targets:
            if target.name in installed:
                self._print_activation_hint(target)

        if skipped:
            self.output.warning(
                "Skipped existing installs (use --force to overwrite): " + ", ".join(skipped)
            )
        if failed:
            self.output.error("Failed installs: " + "; ".join(failed))
            if not installed:
                return 1

        instructions = [
            artifact.install_relpath
            for target in targets
            if target.name in installed
            for artifact in self._artifacts(project_root, target)
            if artifact.kind == "block"
        ]
        self.output.completion_screen(
            "Skills installed" if installed else "Nothing to install",
            f"{len(installed)} agent(s) ready" if installed else "Every selection was skipped",
            details={
                "Installed": ", ".join(installed) or "none",
                "Skipped": ", ".join(skipped) or "none",
                "Project instructions": ", ".join(instructions) or "none",
                "Project": project_root,
            },
            next_steps=["Restart your coding agent so it loads the new skill directory."]
            if installed
            else [],
        )
        return 0

    def _install_one(
        self,
        templates_root: Path,
        project_root: Path,
        target: _AgentTarget,
        *,
        force: bool,
    ) -> list[str]:
        installs = [
            (
                artifact,
                templates_root / artifact.source_relpath,
                project_root / artifact.install_relpath,
            )
            for artifact in self._artifacts(project_root, target)
        ]
        for _artifact, _source, dest in installs:
            self._ensure_inside_project(project_root, dest)
        for _artifact, source, _dest in installs:
            if not source.exists():
                raise FileOperationError(
                    f"Bundled skills template not found: {source}", file_path=str(source)
                )

        existing = [
            dest
            for artifact, _source, dest in installs
            if artifact.kind != "block" and dest.exists()
        ]
        if existing and not force:
            paths = ", ".join(str(dest) for dest in existing)
            raise FileOperationError(
                f"Skill already installed at {paths}. Use --force to overwrite.",
                file_path=str(existing[0]),
            )

        # Build every artifact next to its destination first, then swap it in. Removing the
        # old install before the copy would leave no skill folder if the copy failed.
        # Blocks first: a user file we refuse to edit fails before any directory is created.
        staged: list[tuple[_InstallArtifact, Path, Path]] = []
        try:
            for artifact, source, dest in sorted(installs, key=lambda i: i[0].kind != "block"):
                dest.parent.mkdir(parents=True, exist_ok=True)
                temp = dest.parent / f".{dest.name}.installing-{os.getpid()}"
                self._remove(temp)
                staged.append((artifact, temp, dest))
                if artifact.kind == "folder":
                    shutil.copytree(
                        source,
                        temp,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
                    )
                    if artifact.manifest:
                        self._write_manifest(temp, target.name)
                elif artifact.kind == "block":
                    self._stage_block(artifact, dest, temp)
                elif artifact.rendered:
                    body = block_body(artifact.skill_path)
                    temp.write_text(artifact.frontmatter + body + "\n", encoding="utf-8")
                else:
                    shutil.copyfile(source, temp)
        except BaseException:
            for _artifact, temp, _dest in staged:
                self._remove(temp)
            raise

        return self._commit_staged(staged)

    def _commit_staged(self, staged: list[tuple[_InstallArtifact, Path, Path]]) -> list[str]:
        """Swap every staged artifact into place."""
        installed_paths: list[str] = []
        for artifact, temp, dest in staged:
            if artifact.kind == "block":
                temp.replace(dest)  # atomic: the user's file is never half written
            else:
                self._remove(dest)
                temp.rename(dest)
            installed_paths.append(str(dest))
        return installed_paths

    @staticmethod
    def _artifacts(project_root: Path, target: _AgentTarget) -> tuple[_InstallArtifact, ...]:
        """The target's artifacts, with Claude's block moved to AGENTS.md when CLAUDE.md imports it.

        A CLAUDE.md that holds the line `@AGENTS.md` already loads AGENTS.md, so a second copy
        of the rules in CLAUDE.md would load them twice. The block goes to AGENTS.md (with the
        Claude skill path) and CLAUDE.md is left alone. A symlinked CLAUDE.md never redirects.
        """
        claude_md = project_root / "CLAUDE.md"
        redirect = False
        if claude_md.is_file() and not claude_md.is_symlink():
            lines = claude_md.read_text(encoding="utf-8", errors="replace").splitlines()
            redirect = CLAUDE_IMPORT in lines
        return tuple(
            replace(artifact, install_relpath="AGENTS.md")
            if redirect and artifact.kind == "block" and artifact.install_relpath == "CLAUDE.md"
            else artifact
            for artifact in target.artifacts
        )

    @staticmethod
    def _stage_block(artifact: _InstallArtifact, dest: Path, temp: Path) -> None:
        """Write *dest* with our block set, to *temp*. Text outside the markers is kept as is.

        Missing file: just the block. Markers present: only the text between them changes.
        Otherwise the block is appended after one blank line.
        """
        block = render_block(artifact.skill_path)

        if dest.exists() and not dest.is_file():
            raise FileOperationError(
                f"Refusing to write {dest}: it exists and is not a regular file.",
                file_path=str(dest),
            )
        old = dest.read_bytes() if dest.exists() else None
        if old is None or not old:
            new = block + b"\n"
        elif (start := old.find(BLOCK_START)) != -1:
            end = old.find(BLOCK_END, start)
            if end == -1:
                raise FileOperationError(
                    f"{dest} has a 10xgraph:start marker without a 10xgraph:end marker. "
                    "Fix or remove the marker, then run the command again.",
                    file_path=str(dest),
                )
            new = old[:start] + block + old[end + len(BLOCK_END) :]
        else:
            sep = b"" if old.endswith(b"\n\n") else b"\n" if old.endswith(b"\n") else b"\n\n"
            new = old + sep + block + b"\n"

        temp.write_bytes(new)
        if old is not None:
            shutil.copymode(dest, temp)

    @staticmethod
    def _remove(path: Path) -> None:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif path.exists() or path.is_symlink():
            path.unlink()

    @staticmethod
    def _ensure_inside_project(project_root: Path, dest: Path) -> None:
        """Refuse a destination that is, or sits under, a symlink, or that leaves the project.

        A repo can ship ``.claude`` as a symlink to another directory; installing through it
        would delete and write files outside ``--path``. Every existing component between the
        project root and ``dest`` is checked, then the resolved path is checked as well.
        """
        try:
            parts = dest.relative_to(project_root).parts
        except ValueError:
            parts = None
        if parts is not None:
            current = project_root
            for part in parts:
                current = current / part
                if current.is_symlink():
                    raise FileOperationError(
                        f"Refusing to install through a symlink: {current}. "
                        "Replace it with a real directory or file, or pass a different --path.",
                        file_path=str(current),
                    )
        if parts is None or not dest.resolve().is_relative_to(project_root.resolve()):
            raise FileOperationError(
                f"Refusing to install outside the project directory: {dest}",
                file_path=str(dest),
            )

    def _print_activation_hint(self, target: _AgentTarget) -> None:
        """Tell the user how to make the freshly installed skill take effect.

        Coding agents load skills at session start. When ``10xgraph skills``
        creates the skills directory for the first time during a running session,
        the agent does not watch the new top-level directory until it is
        restarted, so the skill appears "installed but unused". This note makes
        the required restart explicit.
        """
        if target.name == "Claude":
            note = (
                "Restart Claude Code (or run /exit then `claude`) so it loads the new "
                ".claude/skills/ directory. The 10xGraph block in CLAUDE.md (or AGENTS.md when "
                "CLAUDE.md imports it) tells Claude "
                "and its subagents to load the skill first; type /10xgraph to run it manually."
            )
        elif target.name == "Codex":
            note = (
                "Restart Codex so it picks up the new .agents/skills/ directory. The "
                "10xGraph block in AGENTS.md tells Codex to load the skill first."
            )
        elif target.name == "Standard":
            note = (
                "Agents that follow the open standard (Codex, Antigravity, Gemini CLI and "
                "others) read AGENTS.md and .agents/skills/. Restart your agent so it picks "
                "up the skill."
            )
        else:  # GitHub Copilot
            note = (
                "Restart GitHub Copilot / your editor so it loads the new "
                ".github/skills/ directory and .github/instructions/ file."
            )
        self.output.warning(f"Activate: {note}")

    def _write_manifest(self, target_dir: Path, agent_name: str) -> None:
        manifest = {
            "agent": agent_name,
            "cli_version": CLI_VERSION,
            "installed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        (target_dir / _MANIFEST_FILENAME).write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )

    def _print_agents(self) -> None:
        rows = [
            [t.name, t.kind, ", ".join(a.install_relpath for a in t.artifacts)] for t in _TARGETS
        ]
        self.output.print_table(
            ["Agent", "Kind", "Install path (relative to --path)"],
            rows,
            title="Supported agents",
        )
        self.output.info(
            "A block is a 10xGraph section between <!-- 10xgraph:start --> and "
            "<!-- 10xgraph:end --> markers; the rest of that file is left unchanged.",
            emoji=False,
        )

    def _safe_project_root(self, path: str) -> Path:
        project_root = Path(path).resolve()
        if project_root.parent == project_root:
            raise ValidationError(
                f"Refusing to install skills at filesystem root: {project_root}",
                field="path",
            )
        if project_root == Path.home().resolve():
            raise ValidationError(
                f"Refusing to install skills directly into the home directory: {project_root}. "
                "Pass --path pointing at a project directory.",
                field="path",
            )
        return project_root

    def _normalize_agent(self, value: str) -> _AgentTarget:
        key = value.strip().lower()
        if key in _AGENT_LOOKUP:
            return _AGENT_LOOKUP[key]

        valid = "Codex, Claude, GitHub, Standard, or 1, 2, 3, 4"
        raise ValidationError(f"Invalid agent '{value}'. Choose {valid}.", field="agent")

    def _templates_root(self) -> Path:
        cli_dir = Path(__file__).resolve().parents[1]
        return cli_dir / "templates" / "skills"
