"""Explainable decisions for every order the client bot sends.

The user requirement is simple: **every command written to a TRN file must
carry a reason**.  A :class:`Decision` records what was ordered, why, which
rule source supports it and how confident the planner was.  A
:class:`DecisionLog` buffers the decisions of one turn and writes them as
JSONL (machine readable) and Markdown (human readable)::

    bot-logs/<game>/
      turn040/
        race2.jsonl
        race2.md
        index.md

The module has no dependency on the planners: it only knows about decisions,
the standard TRN command names and the file layout.  The planners build
decisions through :func:`decision_for_command`, which keeps actor/command
metadata in one place.

Rule references use the prefixes fixed by ``bots/DECISION-LOG.md``:
``expert:``, ``mined:``, ``bot:``, ``race:``, ``mech:`` and ``heuristic:``.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

#: Allowed rule-source prefixes (see ``bots/DECISION-LOG.md``).
RULE_PREFIXES = ("expert", "mined", "bot", "race", "mech", "heuristic")

#: A real choice between options.
DECISION_KIND = "decision"

#: An idempotent record of the resulting state (final cargo, a kept friendly
#: code, a hold order).  Bookkeeping is written to the log but is not a
#: decision: the analyzer does not count it as one.
BOOKKEEPING_KIND = "bookkeeping"

#: One aggregate record per turn and race: what the bot actually did this
#: turn (builds, ships, colonies, fleet state).  It is a metric source, not
#: a decision: the analyzer and the digest never judge it as one.
TURN_SUMMARY_KIND = "turn-summary"

#: Allowed values of :attr:`Decision.kind`.
DECISION_KINDS = (DECISION_KIND, BOOKKEEPING_KIND, TURN_SUMMARY_KIND)

#: Name of the repeat book kept next to the result file.
REPEAT_STATE_NAME = ".mp_player-decision-repeats.json"

#: Version of the repeat book payload.
REPEAT_STATE_VERSION = 1

#: Fields that may never be empty in a written decision.
REQUIRED_FIELDS = ("turn", "race", "actor", "command", "reason", "rule_ref")

#: Standard TRN order codes the bot writes, with short readable names.
COMMAND_NAMES: dict[int, str] = {
    0x01: "fcode",
    0x02: "speed",
    0x03: "waypoint",
    0x04: "mission",
    0x05: "primary_enemy",
    0x08: "unload",
    0x0A: "intercept",
    0x15: "planet_fcode",
    0x16: "mines",
    0x17: "factories",
    0x18: "defense",
    0x19: "cargo_neutronium",
    0x1A: "cargo_tritanium",
    0x1B: "cargo_duranium",
    0x1C: "cargo_molybdenum",
    0x1D: "cargo_colonists",
    0x1E: "cargo_supplies",
    0x1F: "cargo_credits",
    0x20: "colonist_tax",
    0x21: "native_tax",
    0x22: "build_base",
    0x28: "base_defense",
    0x29: "base_engines",
    0x2A: "base_hulls",
    0x2B: "base_weapons",
    0x2C: "base_engine_store",
    0x2D: "base_hull_store",
    0x2E: "base_beam_store",
    0x2F: "base_torp_store",
    0x34: "base_mission",
    0x35: "base_build",
    0x36: "base_torpedoes",
}


class DecisionError(ValueError):
    """A decision is incomplete or cites an unknown rule source."""


def _timestamp() -> str:
    return datetime.now().isoformat(timespec="seconds")


def command_name(code: int) -> str:
    """Readable name of a TRN order code (``0x04`` -> ``mission``)."""
    code = int(code)
    return COMMAND_NAMES.get(code, f"0x{code:02X}")


def command_actor(code: int, target_id: int) -> dict:
    """The object a TRN order addresses: ship, planet, base or other."""
    code = int(code)
    if 0x01 <= code <= 0x12:
        kind = "ship"
    elif 0x15 <= code <= 0x23:
        kind = "planet"
    elif 0x28 <= code <= 0x36:
        kind = "base"
    else:
        kind = "other"
    return {"kind": kind, "id": int(target_id)}


def make_decision_id(turn: int, race: int, actor: dict, seq: int) -> str:
    """Stable id of one logged decision.

    The format is ``t<turn>-r<race>-<actor.kind><actor.id>-<seq>`` where
    *seq* numbers the decisions of one actor within a turn (1-based, in log
    order).  The same helper is used by :class:`DecisionLog` when it writes a
    record and by the attribution tool when it reads old logs that predate
    the field.
    """
    actor = actor or {}
    kind = str(actor.get("kind") or "?")
    kind = "".join(
        character if character.isalnum() or character in "-_" else "-"
        for character in kind
    ) or "?"
    actor_id = actor.get("id", 0)
    if isinstance(actor_id, bool) or not isinstance(actor_id, int):
        actor_id = 0
    return f"t{int(turn)}-r{int(race)}-{kind}{actor_id}-{int(seq)}"


def normalize_rule_ref(rule_ref) -> list[str]:
    """Turn a single reference or any iterable into a list of strings."""
    if isinstance(rule_ref, str):
        return [rule_ref]
    return [str(reference) for reference in rule_ref]


def validate_rule_ref(reference: str) -> str:
    """Check ``prefix:detail`` against the allowed sources."""
    if not isinstance(reference, str) or not reference.strip():
        raise DecisionError("rule_ref entries must be non-empty strings")
    reference = reference.strip()
    if ":" not in reference:
        raise DecisionError(
            f"rule_ref {reference!r} has no source prefix "
            f"(expected one of {', '.join(RULE_PREFIXES)})"
        )
    prefix, detail = reference.split(":", 1)
    if prefix not in RULE_PREFIXES:
        raise DecisionError(
            f"rule_ref {reference!r} uses unknown source {prefix!r}; "
            f"allowed: {', '.join(RULE_PREFIXES)}"
        )
    if not detail.strip():
        raise DecisionError(f"rule_ref {reference!r} has an empty detail")
    return reference


@dataclass
class Decision:
    """Why one command was sent.

    ``actor`` is ``{"kind": "ship"|"planet"|"base"|..., "id": n}`` and
    ``command`` is ``{"code": int, "name": str, "value": ...}``.  ``turn``,
    ``race``, ``actor``, ``command``, ``reason`` and ``rule_ref`` are
    mandatory: :meth:`validate` rejects a record without them.
    """

    turn: int = 0
    race: int = 0
    timestamp: str = field(default_factory=_timestamp)
    actor: dict = field(default_factory=dict)
    command: dict = field(default_factory=dict)
    summary: str = ""
    reason: str = ""
    rule_ref: list[str] = field(default_factory=list)
    inputs: dict = field(default_factory=dict)
    alternatives: list[dict] = field(default_factory=list)
    confidence: float = 0.5
    #: ``"decision"`` for a real choice, ``"bookkeeping"`` for an idempotent
    #: record of the resulting state.  Old logs have no such field and are
    #: read as decisions.
    kind: str = DECISION_KIND
    #: Structured task metadata from the TaskLedger (task_id, owner, status,
    #: event, prior_task_id, prior_owner, preempted_by, deadline_turn,
    #: assigned_role, pair_id, fuel_budget).  Optional: old logs have no such
    #: field and are read with an empty mapping.
    task: dict = field(default_factory=dict)
    #: Filled by :class:`DecisionLog` (or by a reader of old logs); empty
    #: records stay compatible with the original JSONL schema.
    decision_id: str = ""

    def __post_init__(self) -> None:
        self.rule_ref = normalize_rule_ref(self.rule_ref)
        if isinstance(self.actor, str):
            self.actor = {"kind": self.actor, "id": 0}
        if isinstance(self.command, str):
            self.command = {"code": 0, "name": self.command}
        elif isinstance(self.command, int):
            self.command = {
                "code": self.command,
                "name": command_name(self.command),
            }

    def validate(self) -> "Decision":
        """Raise :class:`DecisionError` unless the record is complete."""
        self.rule_ref = normalize_rule_ref(self.rule_ref)
        if isinstance(self.turn, bool) or not isinstance(self.turn, int):
            raise DecisionError(f"turn must be an integer, got {self.turn!r}")
        if self.turn < 0:
            raise DecisionError(f"turn must be >= 0, got {self.turn}")
        if isinstance(self.race, bool) or not isinstance(self.race, int):
            raise DecisionError(f"race must be an integer, got {self.race!r}")
        if not 0 <= self.race <= 11:
            raise DecisionError(f"race must be within 0..11, got {self.race}")
        if not isinstance(self.timestamp, str) or not self.timestamp.strip():
            raise DecisionError("timestamp must be a non-empty string")
        if not isinstance(self.actor, dict):
            raise DecisionError("actor must be a mapping")
        if not isinstance(self.actor.get("kind"), str) or not self.actor["kind"]:
            raise DecisionError("actor.kind must be a non-empty string")
        if "id" in self.actor and (
            isinstance(self.actor["id"], bool)
            or not isinstance(self.actor["id"], int)
        ):
            raise DecisionError("actor.id must be an integer")
        if not isinstance(self.command, dict):
            raise DecisionError("command must be a mapping")
        if isinstance(self.command.get("code"), bool) or not isinstance(
            self.command.get("code"), int
        ):
            raise DecisionError("command.code must be an integer")
        if (
            not isinstance(self.command.get("name"), str)
            or not self.command["name"]
        ):
            raise DecisionError("command.name must be a non-empty string")
        if not isinstance(self.summary, str):
            raise DecisionError("summary must be a string")
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise DecisionError("reason must be a non-empty string")
        if not isinstance(self.rule_ref, list) or not self.rule_ref:
            raise DecisionError(
                "rule_ref must contain at least one rule source"
            )
        for reference in self.rule_ref:
            validate_rule_ref(reference)
        if not isinstance(self.inputs, dict):
            raise DecisionError("inputs must be a mapping")
        if not isinstance(self.alternatives, list) or any(
            not isinstance(alternative, dict)
            for alternative in self.alternatives
        ):
            raise DecisionError("alternatives must be a list of mappings")
        if isinstance(self.confidence, bool) or not isinstance(
            self.confidence, (int, float)
        ):
            raise DecisionError("confidence must be a number")
        if not 0.0 <= float(self.confidence) <= 1.0:
            raise DecisionError(
                f"confidence must be within 0..1, got {self.confidence}"
            )
        if self.kind not in DECISION_KINDS:
            allowed = ", ".join(DECISION_KINDS)
            raise DecisionError(
                f"kind must be one of {allowed}, got {self.kind!r}"
            )
        if self.task:
            if not isinstance(self.task, dict):
                raise DecisionError("task must be a mapping")
            for key in ("task_id", "owner", "status", "event"):
                if key in self.task and not isinstance(self.task[key], str):
                    raise DecisionError(f"task.{key} must be a string")
            fuel_budget = self.task.get("fuel_budget")
            if fuel_budget is not None:
                if not isinstance(fuel_budget, dict):
                    raise DecisionError("task.fuel_budget must be a mapping")
                for key, value in fuel_budget.items():
                    if isinstance(value, bool) or not isinstance(value, int):
                        raise DecisionError(
                            f"task.fuel_budget.{key} must be an integer"
                        )
        if self.decision_id and not isinstance(self.decision_id, str):
            raise DecisionError("decision_id must be a string")
        return self

    def to_dict(self) -> dict:
        """The record exactly as it is written to JSONL."""
        self.validate()
        data = {
            "turn": self.turn,
            "race": self.race,
            "timestamp": self.timestamp,
            "actor": dict(self.actor),
            "command": dict(self.command),
            "summary": self.summary,
            "reason": self.reason,
            "rule_ref": list(self.rule_ref),
            "inputs": dict(self.inputs),
            "alternatives": [dict(alternative) for alternative in self.alternatives],
            "confidence": float(self.confidence),
            "kind": self.kind,
        }
        if self.task:
            data["task"] = dict(self.task)
        if self.decision_id:
            data["decision_id"] = self.decision_id
        return data


def decision_for_command(
    command,
    *,
    turn: int,
    race: int,
    summary: str,
    reason: str,
    rule_ref,
    inputs: dict | None = None,
    alternatives: list[dict] | None = None,
    confidence: float = 0.5,
    timestamp: str | None = None,
    kind: str = DECISION_KIND,
    task: dict | None = None,
) -> Decision:
    """Build a :class:`Decision` for one :class:`~vgap_bot.model.TrnCommand`.

    *command* only needs ``code``, ``target_id`` and (optionally) ``params``
    or ``long_param``, so this helper works for any order object.
    """
    code = int(command.code)
    params = list(getattr(command, "params", ()) or ())
    if params:
        value = params[0]
    else:
        value = getattr(command, "long_param", None)
    return Decision(
        turn=turn,
        race=race,
        timestamp=timestamp or _timestamp(),
        actor=command_actor(code, command.target_id),
        command={"code": code, "name": command_name(code), "value": value},
        summary=summary,
        reason=reason,
        rule_ref=normalize_rule_ref(rule_ref),
        inputs=inputs or {},
        alternatives=alternatives or [],
        confidence=confidence,
        kind=kind,
        task=task if task is not None else {},
    )


def repeat_signature(decision: Decision) -> str:
    """Identity of a repeatable record: actor, command and reason."""
    actor = decision.actor or {}
    command = decision.command or {}
    return json.dumps(
        [
            actor.get("kind"),
            actor.get("id"),
            command.get("code"),
            command.get("name"),
            command.get("value"),
            decision.reason,
        ],
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )


def repeat_state_path(
    rst_path: str | Path | None, player: int
) -> Path | None:
    """Where the repeat book of *player* lives (next to the result file).

    The player number is part of the name, like the other ``.mp_player-*``
    state books, so several races sharing one game directory never
    overwrite each other.
    """
    if rst_path is None:
        return None
    name = REPEAT_STATE_NAME
    if name.endswith(".json"):
        name = f"{name[:-5]}-{int(player)}.json"
    return Path(rst_path).parent / name


@dataclass
class RepeatBook:
    """Bookkeeping records already written on the previous turn.

    A bookkeeping record is written once per streak: the book stores the
    last turn of every ``(actor, command, reason)`` signature, so an
    identical hold is not logged every turn, while a hold that resumes
    after a different order is logged again.  The file lives next to the
    result file like the other state books; a missing or corrupt file
    simply suppresses nothing.
    """

    last: dict[str, int] = field(default_factory=dict)
    path: Path | None = None

    def should_record(self, decision: Decision) -> bool:
        """False when *decision* repeats a bookkeeping record of last turn."""
        if decision.kind != BOOKKEEPING_KIND:
            return True
        last = self.last.get(repeat_signature(decision))
        return last != decision.turn and last != decision.turn - 1

    def remember(self, decision: Decision) -> None:
        if decision.kind == BOOKKEEPING_KIND:
            self.last[repeat_signature(decision)] = decision.turn

    def prune(self, turn: int) -> None:
        """Drop signatures that cannot continue a streak next turn."""
        self.last = {
            signature: last
            for signature, last in self.last.items()
            if last >= turn - 1
        }

    def to_json(self) -> dict:
        return {
            "version": REPEAT_STATE_VERSION,
            "last": dict(sorted(self.last.items())),
        }

    @classmethod
    def from_json(cls, data, *, path: Path | None = None) -> "RepeatBook":
        if not isinstance(data, dict):
            return cls(path=path)
        last: dict[str, int] = {}
        raw = data.get("last")
        if isinstance(raw, dict):
            for signature, turn in raw.items():
                if not isinstance(signature, str):
                    continue
                if isinstance(turn, bool) or not isinstance(turn, int):
                    continue
                last[signature] = turn
        return cls(last=last, path=path)

    @classmethod
    def load(cls, path: str | Path | None) -> "RepeatBook":
        """Read the book, falling back to ``.bak`` when the file is broken."""
        if path is None:
            return cls()
        path = Path(path)
        for candidate in (path, path.with_name(path.name + ".bak")):
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            return cls.from_json(data, path=path)
        return cls(path=path)

    def save(self, path: str | Path | None = None) -> Path | None:
        """Atomically write the book (keeping the previous file as ``.bak``)."""
        destination = Path(path) if path is not None else self.path
        if destination is None:
            return None
        destination.parent.mkdir(parents=True, exist_ok=True)
        backup = destination.with_name(destination.name + ".bak")
        if destination.exists():
            try:
                os.replace(destination, backup)
            except OSError:
                pass
        temporary = destination.with_name(destination.name + ".tmp")
        temporary.write_text(
            json.dumps(self.to_json(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, destination)
        self.path = destination
        return destination


class DecisionLog:
    """Buffer decisions for one game and write them per turn and race.

    ``directory`` is the root log directory (``bot-logs`` by default at the
    call site); ``game`` is the sub-directory name.  Passing
    ``directory=None`` or ``enabled=False`` disables the log completely:
    :meth:`record` becomes a no-op and :meth:`write` creates no files.

    With a *repeat_book*, an identical bookkeeping record (same actor,
    command and reason as the previous turn) is collapsed into its first
    occurrence; real decisions are never collapsed.
    """

    def __init__(
        self,
        directory: str | Path | None = None,
        *,
        game: str | None = None,
        enabled: bool = True,
        repeat_book: RepeatBook | None = None,
    ):
        self.directory = Path(directory) if directory is not None else None
        self.game = game or "game"
        self.enabled = bool(enabled and self.directory is not None)
        self.repeat_book = repeat_book
        self._turns: dict[int, dict[int, list[Decision]]] = {}
        self._sequences: dict[tuple, int] = {}
        self._suppressed: dict[tuple[int, int], int] = {}

    # -- recording -------------------------------------------------------
    def record(self, decision: Decision) -> Decision:
        """Add one decision; disabled logs accept it and keep nothing."""
        if not self.enabled:
            return decision
        decision.validate()
        book = self.repeat_book
        if book is not None and not book.should_record(decision):
            # The streak continues: remember the turn so the next turn is
            # still recognised as a repeat, but do not write another line.
            book.remember(decision)
            key = (decision.turn, decision.race)
            self._suppressed[key] = self._suppressed.get(key, 0) + 1
            self._turns.setdefault(decision.turn, {}).setdefault(
                decision.race, []
            )
            return decision
        key = (
            decision.turn,
            decision.race,
            decision.actor.get("kind"),
            decision.actor.get("id"),
        )
        sequence = self._sequences.get(key, 0) + 1
        self._sequences[key] = sequence
        if not decision.decision_id:
            decision.decision_id = make_decision_id(
                decision.turn, decision.race, decision.actor, sequence
            )
        if book is not None:
            book.remember(decision)
        self._turns.setdefault(decision.turn, {}).setdefault(
            decision.race, []
        ).append(decision)
        return decision

    @property
    def suppressed(self) -> int:
        """How many repeated bookkeeping records were collapsed."""
        return sum(self._suppressed.values())

    def extend(self, decisions) -> None:
        for decision in decisions:
            self.record(decision)

    def clear(self) -> None:
        self._turns.clear()
        self._sequences.clear()
        self._suppressed.clear()

    @property
    def count(self) -> int:
        return sum(
            len(records)
            for races in self._turns.values()
            for records in races.values()
        )

    @property
    def turns(self) -> list[int]:
        return sorted(self._turns)

    def records(
        self, turn: int | None = None, race: int | None = None
    ) -> list[Decision]:
        turns = [turn] if turn is not None else self.turns
        records: list[Decision] = []
        for current in turns:
            races = self._turns.get(current, {})
            for current_race in sorted(races):
                if race is not None and current_race != race:
                    continue
                records.extend(races[current_race])
        return records

    # -- writing ---------------------------------------------------------
    def turn_directory(self, turn: int) -> Path:
        assert self.directory is not None
        return self.directory / self.game / f"turn{turn:03d}"

    def write(self) -> list[Path]:
        """Write every buffered turn; returns the files created."""
        written: list[Path] = []
        for turn in self.turns:
            written.extend(self.write_turn(turn))
        return written

    def write_turn(self, turn: int) -> list[Path]:
        """Write ``raceN.jsonl``/``raceN.md`` and ``index.md`` for *turn*."""
        if not self.enabled:
            return []
        races = self._turns.get(turn, {})
        if not races:
            return []
        directory = self.turn_directory(turn)
        directory.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []
        for race in sorted(races):
            records = races[race]
            jsonl = directory / f"race{race}.jsonl"
            jsonl.write_text(
                "".join(
                    json.dumps(record.to_dict(), ensure_ascii=False) + "\n"
                    for record in records
                ),
                encoding="utf-8",
            )
            markdown = directory / f"race{race}.md"
            markdown.write_text(
                self._markdown(
                    turn,
                    race,
                    records,
                    self._suppressed.get((turn, race), 0),
                ),
                encoding="utf-8",
            )
            written.extend((jsonl, markdown))
        index = directory / "index.md"
        index.write_text(self._index(turn, races), encoding="utf-8")
        written.append(index)
        return written

    @staticmethod
    def _markdown(
        turn: int,
        race: int,
        records: list[Decision],
        suppressed: int = 0,
    ) -> str:
        lines = [
            f"# Turn {turn} · race {race}",
            "",
            f"{len(records)} command(s) with a reason.",
            "",
        ]
        if suppressed:
            lines.extend(
                [
                    f"{suppressed} repeated bookkeeping record(s) collapsed "
                    "into their first occurrence.",
                    "",
                ]
            )
        for number, record in enumerate(records, 1):
            command = record.command
            actor = record.actor
            lines.append(
                f"## {number}. {actor.get('kind', '?')} "
                f"#{actor.get('id', 0)} · {command.get('name', '?')} "
                f"(`0x{int(command.get('code', 0)):02X}`)"
            )
            lines.append("")
            if record.summary:
                lines.append(f"**Summary:** {record.summary}")
                lines.append("")
            lines.append(f"**Why:** {record.reason}")
            lines.append("")
            lines.append(
                "**Rules:** "
                + ", ".join(f"`{reference}`" for reference in record.rule_ref)
            )
            lines.append("")
            lines.append(f"**Confidence:** {record.confidence:.2f}")
            lines.append("")
            if record.kind != DECISION_KIND:
                lines.append(f"**Kind:** {record.kind}")
                lines.append("")
            if record.inputs:
                values = ", ".join(
                    f"`{key}={value}`"
                    for key, value in sorted(record.inputs.items())
                )
                lines.append(f"**Inputs:** {values}")
                lines.append("")
            for alternative in record.alternatives:
                option = alternative.get("option", "?")
                why_not = alternative.get("why_not", "")
                lines.append(f"- alternative `{option}`: {why_not}")
            if record.alternatives:
                lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    @staticmethod
    def _index(turn: int, races: dict[int, list[Decision]]) -> str:
        lines = [
            f"# Turn {turn}",
            "",
            "| Race | Commands | Rule sources | Files |",
            "|---:|---:|---|---|",
        ]
        for race, records in sorted(races.items()):
            sources = sorted(
                {
                    reference
                    for record in records
                    for reference in record.rule_ref
                }
            )
            lines.append(
                f"| {race} | {len(records)} | "
                f"{', '.join(f'`{source}`' for source in sources)} | "
                f"[jsonl](race{race}.jsonl) · [md](race{race}.md) |"
            )
        return "\n".join(lines) + "\n"


__all__ = [
    "BOOKKEEPING_KIND",
    "COMMAND_NAMES",
    "DECISION_KIND",
    "DECISION_KINDS",
    "Decision",
    "DecisionError",
    "DecisionLog",
    "REPEAT_STATE_NAME",
    "REQUIRED_FIELDS",
    "RULE_PREFIXES",
    "RepeatBook",
    "TURN_SUMMARY_KIND",
    "command_actor",
    "command_name",
    "decision_for_command",
    "make_decision_id",
    "normalize_rule_ref",
    "repeat_signature",
    "repeat_state_path",
    "validate_rule_ref",
]
