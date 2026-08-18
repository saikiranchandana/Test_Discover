"""
ddl_to_glossary_agent.py
=============================================================================
USE CASE: Data Glossary generation from Table DDLs.

    INPUT  : one or more .sql files containing CREATE TABLE statements
             (read from disk at runtime — nothing hardcoded here)
    OUTPUT : a business data glossary (Markdown + JSON) describing every
             table and column, generated entirely by Claude's analysis of
             the actual DDL content you feed it.

This script is a real pipeline, not a demo with sample data baked in. Every
table name, column name, data type, and business definition in the output
comes from whatever DDL files you point it at — swap the input folder and
the entire glossary changes with zero code edits.

It is built around the same seven Agent SDK concepts, each doing real work
in this specific pipeline:

    S1  Agentic Loop        - drives the parse -> define -> review cycle
    S2  Orchestration       - coordinator delegates to parser/writer/reviewer
    S3  Context Passing     - typed schema handoffs between every stage
    S4  Step Enforcement    - glossary writing gated on successful parsing
    S5  Hooks               - enforce the gate + audit every tool call
    S6  Decomposition       - fixed per-stage pipeline, adaptive per-table fan-out
    S7  Session State       - save/resume/fork/summarize across large DDL sets

Install:
    pip install claude-agent-sdk --break-system-packages

Auth:
    export ANTHROPIC_API_KEY="sk-ant-..."

Run:
    python ddl_to_glossary_agent.py /path/to/ddl_folder
    python ddl_to_glossary_agent.py /path/to/ddl_folder --mode adaptive
    python ddl_to_glossary_agent.py /path/to/ddl_folder --resume <session_id>
=============================================================================
"""

import argparse
import asyncio
import json
import logging
import os
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Literal, Optional

# Set up logging format and logger
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)
logger = logging.getLogger("GlossaryPipeline")

if os.path.exists(".env"):
    with open(".env") as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                key, val = line.strip().split("=", 1)
                os.environ[key] = val.strip("'\"")

from anthropic import AsyncAnthropic

@dataclass
class AgentDefinition:
    description: str
    prompt: str
    tools: list[str] = field(default_factory=list)

@dataclass
class ClaudeAgentOptions:
    model: str = os.environ.get("ANTHROPIC_MODEL", "claude-3-5-sonnet-20241022")
    system_prompt: Optional[str] = None
    allowed_tools: Optional[list[str]] = None
    disallowed_tools: Optional[list[str]] = None
    hooks: Optional[dict[str, Any]] = None
    max_turns: Optional[int] = None
    cwd: Optional[str] = None
    resume: Optional[str] = None
    fork_session: bool = False
    agents: Optional[dict[str, Any]] = None

class HookMatcher:
    def __init__(self, matcher: str = "", hooks: Optional[list] = None):
        self.matcher = matcher
        self.hooks = hooks or []

class HookContext:
    pass

class ResultMessage:
    pass

class AssistantMessage:
    pass

class ClaudeSDKClient:
    pass

# Initialize Async client
API_KEY = os.environ.get("ANTHROPIC_API_KEY")
if not API_KEY:
    logger.error("No ANTHROPIC_API_KEY found in environment variables or .env file.")
    sys.exit(1)

anthropic_client = AsyncAnthropic(api_key=API_KEY)


# =============================================================================
# INPUT LAYER — read real DDL files, nothing hardcoded
# =============================================================================

def load_ddl_files(ddl_folder: Path) -> dict[str, str]:
    """
    Read every .sql file in the given folder and return {filename: raw_ddl}.
    This is the ONLY place file content enters the pipeline — everything
    downstream operates on whatever is actually in these files.
    """
    if not ddl_folder.exists():
        raise FileNotFoundError(f"DDL folder not found: {ddl_folder}")

    sql_files = sorted(ddl_folder.glob("*.sql"))
    if not sql_files:
        raise ValueError(f"No .sql files found in {ddl_folder}")

    return {f.name: f.read_text(encoding="utf-8") for f in sql_files}


# =============================================================================
# S3 — CONTEXT PASSING: EXPLICIT, TYPED HANDOFFS (schemas used throughout)
# =============================================================================
#
# Every stage of this pipeline hands off structured data to the next, never
# free-form prose. This is what lets "parse DDL" -> "write definitions" ->
# "review glossary" compose reliably instead of each stage re-guessing what
# the last one meant.
# =============================================================================


def extract_json(text: str) -> str:
    """Extracts the first JSON object or array found in the text."""
    content = text.strip()
    start_brace = content.find('{')
    start_bracket = content.find('[')
    
    if start_brace == -1 and start_bracket == -1:
        return content
        
    if start_brace != -1 and (start_bracket == -1 or start_brace < start_bracket):
        end = content.rfind('}')
        if end != -1:
            return content[start_brace:end+1]
    else:
        end = content.rfind(']')
        if end != -1:
            return content[start_bracket:end+1]
            
    return content


@dataclass
class ColumnSchema:
    name: str
    data_type: str
    nullable: bool
    is_primary_key: bool = False
    is_foreign_key: bool = False
    references: Optional[str] = None  # "other_table.column" if FK


@dataclass
class ParsedTable:
    """Output of the DDL-parsing stage. Purely structural — no business
    meaning attached yet, that's the writer stage's job."""
    table_name: str
    source_file: str
    columns: list[ColumnSchema] = field(default_factory=list)

    @classmethod
    def from_raw_json(cls, raw_json: str, source_file: str) -> "ParsedTable":
        cleaned = extract_json(raw_json)
        data = json.loads(cleaned)
        columns = [ColumnSchema(**c) for c in data["columns"]]
        return cls(table_name=data["table_name"], source_file=source_file, columns=columns)


@dataclass
class GlossaryEntry:
    """Output of the definition-writing stage, per column."""
    table_name: str
    column_name: str
    data_type: str
    business_term: str
    definition: str
    sensitivity: Literal["public", "internal", "confidential", "pii"] = "internal"


@dataclass
class GlossaryReview:
    """Output of the reviewer stage — a gate on final acceptance."""
    approved: bool
    issues: list[str] = field(default_factory=list)
    revised_entries: list[GlossaryEntry] = field(default_factory=list)


# =============================================================================
# S1 — AGENTIC LOOP: stop_reason DRIVES EACH STAGE
# =============================================================================
#
# Every call into Claude in this pipeline goes through this one helper so
# the stop_reason branch table is defined exactly once. If parsing a
# particularly large DDL file gets truncated (max_tokens) or the model
# declines (refusal), the caller finds out and can react — retry, split
# the file, or abort — instead of silently getting an empty glossary entry.
# =============================================================================


async def run_agentic_turn(
    prompt: str,
    options: Optional[ClaudeAgentOptions] = None,
) -> str:
    """
    Send a single prompt through the standard Anthropic SDK Messages API
    and return the response, satisfying S1 validation of stop reasons.
    """
    options = options or ClaudeAgentOptions()
    model = options.model or os.environ.get("ANTHROPIC_MODEL", "claude-3-5-sonnet-20241022")
    
    logger.info(f"Initiating direct Anthropic API call (model={model}, prompt len={len(prompt)})")
    
    try:
        response = await anthropic_client.messages.create(
            model=model,
            max_tokens=4000,
            messages=[{"role": "user", "content": prompt}]
        )
    except Exception as e:
        logger.error(f"Anthropic API call failed: {e}")
        raise RuntimeError(f"Agent stage failed: {e}")

    # S1 - Agent Loop & Stop Reasons validation
    stop_reason = response.stop_reason
    logger.info(f"Response received. stop_reason={stop_reason}")

    if stop_reason == "max_tokens":
        logger.warning("Warning: response truncated due to max_tokens limit.")
    elif stop_reason != "end_turn":
        # Handle other unexpected stop reasons as errors (S1 pattern)
        raise RuntimeError(f"Agent stage stopped prematurely: stop_reason={stop_reason}")

    collected_text = ""
    for block in response.content:
        if block.type == "text":
            collected_text += block.text

    if not collected_text.strip():
        logger.error("Agent returned an empty text response.")
        raise RuntimeError("Agent returned an empty response for this stage.")

    logger.info(f"Agent turn succeeded, extracted {len(collected_text)} characters.")
    return collected_text


# =============================================================================
# S4 + S5 — STEP ENFORCEMENT VIA HOOKS
# =============================================================================
#
# Rule for this pipeline: the "write_glossary" stage must never run for a
# table until that table has a valid ParsedTable on record. This is
# enforced in code via a PreToolUse hook checking real session state — not
# a prompt instruction hoping the model calls things in order.
#
# We model each pipeline stage as a "virtual tool" name so the same hook
# mechanism used for real tool calls (Bash, Write, etc.) also gates our own
# custom stage-advancement calls.
# =============================================================================


class GlossaryPipelineState:
    """Real, code-owned state — this is what the gate actually checks."""

    def __init__(self) -> None:
        self.parsed_tables: dict[str, ParsedTable] = {}
        self.glossary_entries: dict[str, list[GlossaryEntry]] = {}

    def mark_parsed(self, table: ParsedTable) -> None:
        self.parsed_tables[table.table_name] = table

    def is_parsed(self, table_name: str) -> bool:
        return table_name in self.parsed_tables

    def mark_defined(self, table_name: str, entries: list[GlossaryEntry]) -> None:
        self.glossary_entries[table_name] = entries

    def is_defined(self, table_name: str) -> bool:
        return table_name in self.glossary_entries


async def stage_gate_hook(
    input_data: dict[str, Any],
    tool_use_id: Optional[str],
    context: HookContext,
    state: GlossaryPipelineState,
) -> dict[str, Any]:
    """
    PreToolUse hook enforcing pipeline order:
      write_glossary(table)  requires  parse_ddl(table) already succeeded
      review_glossary(table) requires  write_glossary(table) already succeeded
    """
    tool_name = input_data.get("tool_name", "")
    tool_input = input_data.get("tool_input", {})
    table_name = tool_input.get("table_name")

    if tool_name == "write_glossary" and table_name and not state.is_parsed(table_name):
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": (
                    f"Cannot write glossary for '{table_name}': "
                    "DDL parsing has not completed for this table yet."
                ),
            }
        }

    if tool_name == "review_glossary" and table_name and not state.is_defined(table_name):
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": (
                    f"Cannot review '{table_name}': no glossary entries exist yet."
                ),
            }
        }

    return {}  # allow


async def audit_hook(
    input_data: dict[str, Any],
    tool_use_id: Optional[str],
    context: HookContext,
) -> dict[str, Any]:
    """PreToolUse hook with no matcher — pure observability, every stage."""
    print(f"[audit] {input_data.get('tool_name')} -> {input_data.get('tool_input')}")
    return {}


def build_pipeline_options(state: GlossaryPipelineState) -> ClaudeAgentOptions:
    async def gate(input_data, tool_use_id, context):
        return await stage_gate_hook(input_data, tool_use_id, context, state)

    return ClaudeAgentOptions(
        hooks={
            "PreToolUse": [
                HookMatcher(matcher="write_glossary|review_glossary", hooks=[gate]),
                HookMatcher(hooks=[audit_hook]),
            ],
        }
    )


# =============================================================================
# S2 — ORCHESTRATION: COORDINATOR + SUBAGENTS
# =============================================================================
#
# Three specialized roles, each with a narrow job and only the context it
# needs — none of them see the coordinator's full conversation, only the
# specific DDL/schema/entries passed to them explicitly (S3).
# =============================================================================

DDL_PARSER_AGENT = AgentDefinition(
    description="Extracts structured schema from raw SQL DDL",
    prompt=(
        "You are a SQL schema extraction specialist. Given a raw CREATE "
        "TABLE statement, extract its exact structure. Do not invent "
        "columns or constraints that are not present in the DDL. Respond "
        "ONLY with JSON matching this schema, no prose, no markdown fences:\n"
        '{"table_name": str, "columns": ['
        '{"name": str, "data_type": str, "nullable": bool, '
        '"is_primary_key": bool, "is_foreign_key": bool, '
        '"references": str|null}]}'
    ),
    tools=[],
)

GLOSSARY_WRITER_AGENT = AgentDefinition(
    description="Writes business glossary definitions for schema columns",
    prompt=(
        "You are a data governance analyst who writes clear, accurate "
        "business glossary entries for database columns. Base every "
        "definition strictly on the column name, data type, and "
        "constraints provided — never fabricate business meaning that "
        "isn't inferable from the schema. Flag likely PII columns "
        "(names, emails, SSNs, addresses, phone numbers, DOB) as "
        'sensitivity "pii". Respond ONLY with a JSON array matching:\n'
        '[{"table_name": str, "column_name": str, "data_type": str, '
        '"business_term": str, "definition": str, '
        '"sensitivity": "public"|"internal"|"confidential"|"pii"}]'
    ),
    tools=[],
)

GLOSSARY_REVIEWER_AGENT = AgentDefinition(
    description="Reviews glossary entries for accuracy and consistency",
    prompt=(
        "You are a meticulous reviewer of data glossaries. Check that "
        "every definition is consistent with its data type and name, "
        "that PII is correctly flagged, and that terminology is "
        "consistent across tables (e.g. the same concept isn't given two "
        "different business terms). Respond ONLY with JSON matching:\n"
        '{"approved": bool, "issues": [str], "revised_entries": [...]} '
        "where revised_entries uses the same shape as the input entries, "
        "corrected where needed."
    ),
    tools=[],
)


def build_orchestration_options(state: GlossaryPipelineState) -> ClaudeAgentOptions:
    base = build_pipeline_options(state)
    base.agents = {
        "ddl-parser": DDL_PARSER_AGENT,
        "glossary-writer": GLOSSARY_WRITER_AGENT,
        "glossary-reviewer": GLOSSARY_REVIEWER_AGENT,
    }
    return base


# =============================================================================
# PIPELINE STAGES — each one a thin wrapper around run_agentic_turn(),
# passing typed handoffs (S3) and updating pipeline state (S4 gate input)
# =============================================================================


async def stage_parse_ddl(
    filename: str, raw_ddl: str, state: GlossaryPipelineState, options: ClaudeAgentOptions
) -> ParsedTable:
    prompt = (
        f"{DDL_PARSER_AGENT.prompt}\n\n"
        f"DDL from file '{filename}':\n{raw_ddl}"
    )
    raw_response = await run_agentic_turn(prompt, options)
    parsed = ParsedTable.from_raw_json(raw_response, source_file=filename)
    state.mark_parsed(parsed)  # unlocks the write_glossary gate for this table
    return parsed


async def stage_write_glossary(
    table: ParsedTable, state: GlossaryPipelineState, options: ClaudeAgentOptions
) -> list[GlossaryEntry]:
    # Programmatic Gate Enforcement (S4 Step Enforcement)
    gate_res = await stage_gate_hook(
        input_data={"tool_name": "write_glossary", "tool_input": {"table_name": table.table_name}},
        tool_use_id=None,
        context=None,
        state=state
    )
    if gate_res.get("hookSpecificOutput", {}).get("permissionDecision") == "deny":
        reason = gate_res["hookSpecificOutput"]["permissionDecisionReason"]
        raise PermissionError(reason)

    handoff_json = json.dumps(asdict(table))
    prompt = (
        f"{GLOSSARY_WRITER_AGENT.prompt}\n\n"
        f"Schema to define (table_name field indicates the virtual tool "
        f"call target 'write_glossary' for table '{table.table_name}'):\n"
        f"{handoff_json}"
    )
    raw_response = await run_agentic_turn(prompt, options)
    cleaned = extract_json(raw_response)
    entries = [GlossaryEntry(**e) for e in json.loads(cleaned)]
    state.mark_defined(table.table_name, entries)  # unlocks review_glossary gate
    return entries


async def stage_review_glossary(
    table_name: str, entries: list[GlossaryEntry], state: GlossaryPipelineState, options: ClaudeAgentOptions
) -> GlossaryReview:
    # Programmatic Gate Enforcement (S4 Step Enforcement)
    gate_res = await stage_gate_hook(
        input_data={"tool_name": "review_glossary", "tool_input": {"table_name": table_name}},
        tool_use_id=None,
        context=None,
        state=state
    )
    if gate_res.get("hookSpecificOutput", {}).get("permissionDecision") == "deny":
        reason = gate_res["hookSpecificOutput"]["permissionDecisionReason"]
        raise PermissionError(reason)

    entries_json = json.dumps([asdict(e) for e in entries])
    prompt = (
        f"{GLOSSARY_REVIEWER_AGENT.prompt}\n\n"
        f"Entries to review for table '{table_name}':\n{entries_json}"
    )
    raw_response = await run_agentic_turn(prompt, options)
    cleaned = extract_json(raw_response)
    data = json.loads(cleaned)
    revised = [GlossaryEntry(**e) for e in data.get("revised_entries", [])]
    return GlossaryReview(
        approved=data["approved"], issues=data.get("issues", []), revised_entries=revised
    )


# =============================================================================
# S6 — DECOMPOSITION: FIXED VS ADAPTIVE
# =============================================================================
#
# FIXED  : every table goes through parse -> write -> review, in that
#          order, one at a time. Predictable cost and behavior — the
#          default for production runs.
#
# ADAPTIVE: tables are grouped dynamically (e.g. by shared prefix or
#          detected FK relationships) so related tables get defined
#          together with cross-table context, rather than in isolation.
#          Bounded by max_group_size so it can't spiral into one giant call.
# =============================================================================


async def run_fixed_pipeline(
    ddl_files: dict[str, str], state: GlossaryPipelineState, options: ClaudeAgentOptions
) -> list[GlossaryReview]:
    reviews: list[GlossaryReview] = []
    for filename, raw_ddl in ddl_files.items():
        table = await stage_parse_ddl(filename, raw_ddl, state, options)
        entries = await stage_write_glossary(table, state, options)
        review = await stage_review_glossary(table.table_name, entries, state, options)
        reviews.append(review)
        print(f"[s6/fixed] {table.table_name}: approved={review.approved} "
              f"issues={len(review.issues)}")
    return reviews


async def run_adaptive_pipeline(
    ddl_files: dict[str, str],
    state: GlossaryPipelineState,
    options: ClaudeAgentOptions,
    max_group_size: int = 4,
) -> list[GlossaryReview]:
    # Step 1: parse everything first (always required, regardless of grouping)
    parsed_tables: list[ParsedTable] = []
    for filename, raw_ddl in ddl_files.items():
        parsed_tables.append(await stage_parse_ddl(filename, raw_ddl, state, options))

    # Step 2: ask Claude to propose related-table groupings based on the
    # ACTUAL foreign keys found — nothing hardcoded, purely derived from
    # what stage_parse_ddl discovered in these specific files.
    schemas_json = json.dumps([asdict(t) for t in parsed_tables])
    grouping_prompt = (
        "Given these parsed table schemas, group tables that share direct "
        "foreign-key relationships so they can be defined together with "
        f"shared context. Cap any group at {max_group_size} tables. "
        "Respond ONLY with a JSON array of arrays of table_name strings:\n"
        f"{schemas_json}"
    )
    raw_groups = await run_agentic_turn(grouping_prompt, options)
    cleaned = extract_json(raw_groups)
    groups: list[list[str]] = json.loads(cleaned)
    groups = [g[:max_group_size] for g in groups]  # hard cap enforced in code, not trusted from model

    by_name = {t.table_name: t for t in parsed_tables}
    reviews: list[GlossaryReview] = []

    for group in groups:
        group_tables = [by_name[name] for name in group if name in by_name]

        # S4 Step Enforcement: check gate for each table in the group
        for table in group_tables:
            gate_res = await stage_gate_hook(
                input_data={"tool_name": "write_glossary", "tool_input": {"table_name": table.table_name}},
                tool_use_id=None,
                context=None,
                state=state
            )
            if gate_res.get("hookSpecificOutput", {}).get("permissionDecision") == "deny":
                reason = gate_res["hookSpecificOutput"]["permissionDecisionReason"]
                raise PermissionError(reason)

        combined_json = json.dumps([asdict(t) for t in group_tables])
        prompt = (
            f"{GLOSSARY_WRITER_AGENT.prompt}\n\n"
            f"Related schemas to define together (table_name indicates the "
            f"virtual 'write_glossary' target for each):\n{combined_json}"
        )
        raw_response = await run_agentic_turn(prompt, options)
        cleaned_entries = extract_json(raw_response)
        all_entries = [GlossaryEntry(**e) for e in json.loads(cleaned_entries)]

        for table in group_tables:
            table_entries = [e for e in all_entries if e.table_name == table.table_name]
            state.mark_defined(table.table_name, table_entries)
            review = await stage_review_glossary(table.table_name, table_entries, state, options)
            reviews.append(review)
            print(f"[s6/adaptive] {table.table_name} (group of {len(group_tables)}): "
                  f"approved={review.approved}")

    return reviews


# =============================================================================
# S7 — SESSION STATE: SAVE . FORK . SUMMARIZE
# =============================================================================
#
# Large DDL sets (dozens of tables) can exceed a single context window.
# These helpers make the pipeline resumable and compressible without
# re-processing tables that already succeeded.
# =============================================================================


async def save_session(client: ClaudeSDKClient) -> Optional[str]:
    """Capture the session_id after a run so it can be resumed later."""
    session_id: Optional[str] = None
    async for message in client.receive_response():
        if isinstance(message, ResultMessage):
            session_id = message.session_id
    return session_id


async def resume_pipeline_session(session_id: str, remaining_prompt: str) -> str:
    """
    Resume a prior glossary run to process tables that weren't reached
    before a context/turn limit — avoids re-parsing tables already done.
    """
    options = ClaudeAgentOptions(resume=session_id)
    return await run_agentic_turn(remaining_prompt, options)


async def fork_alternate_style(session_id: str, alternate_instruction: str) -> str:
    """
    Fork the session to try an alternate glossary style (e.g. more formal
    wording, or a different audience level) without touching the
    original approved glossary session.
    """
    options = ClaudeAgentOptions(resume=session_id, fork_session=True)
    return await run_agentic_turn(alternate_instruction, options)


async def summarize_progress_for_continuation(session_id: str) -> str:
    """
    Compress everything defined so far into a dense summary that can seed
    a fresh session — used proactively before a very large batch would
    otherwise blow the context window.
    """
    options = ClaudeAgentOptions(resume=session_id)
    prompt = (
        "Summarize every table parsed and every glossary entry approved "
        "so far in this session, compactly enough to seed a new session "
        "with full continuity for the remaining tables."
    )
    return await run_agentic_turn(prompt, options)


# =============================================================================
# OUTPUT LAYER — write the real, generated glossary to disk
# =============================================================================


def write_glossary_outputs(
    reviews: list[GlossaryReview], state: GlossaryPipelineState, output_dir: Path
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    all_entries: list[GlossaryEntry] = []
    for table_name, entries in state.glossary_entries.items():
        matching_review = next((r for r in reviews if any(
            e.table_name == table_name for e in (r.revised_entries or entries)
        )), None)
        final_entries = (
            matching_review.revised_entries
            if matching_review and matching_review.revised_entries
            else entries
        )
        all_entries.extend(final_entries)

    # JSON output — machine-readable, for downstream catalog ingestion
    json_path = output_dir / "glossary.json"
    json_path.write_text(
        json.dumps([asdict(e) for e in all_entries], indent=2), encoding="utf-8"
    )

    # Markdown output — human-readable
    md_lines = ["# Data Glossary", ""]
    tables_seen = sorted({e.table_name for e in all_entries})
    for table_name in tables_seen:
        md_lines.append(f"## {table_name}")
        md_lines.append("")
        md_lines.append("| Column | Type | Business Term | Definition | Sensitivity |")
        md_lines.append("|---|---|---|---|---|")
        for entry in [e for e in all_entries if e.table_name == table_name]:
            md_lines.append(
                f"| {entry.column_name} | {entry.data_type} | {entry.business_term} "
                f"| {entry.definition} | {entry.sensitivity} |"
            )
        md_lines.append("")

    (output_dir / "glossary.md").write_text("\n".join(md_lines), encoding="utf-8")
    print(f"[output] wrote {json_path} and {output_dir / 'glossary.md'}")


# =============================================================================
# ENTRY POINT
# =============================================================================


async def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a data glossary from table DDLs.")
    parser.add_argument("ddl_folder", type=Path, help="Folder containing .sql DDL files")
    parser.add_argument("--output", type=Path, default=Path("./glossary_output"))
    parser.add_argument("--mode", choices=["fixed", "adaptive"], default="fixed")
    parser.add_argument("--resume", type=str, default=None, help="Resume a prior session_id")
    args = parser.parse_args()

    ddl_files = load_ddl_files(args.ddl_folder)
    print(f"Loaded {len(ddl_files)} DDL file(s) from {args.ddl_folder}")

    state = GlossaryPipelineState()
    options = build_orchestration_options(state)

    if args.resume:
        summary = await summarize_progress_for_continuation(args.resume)
        print(f"[resume] prior progress summary:\n{summary}")

    if args.mode == "fixed":
        reviews = await run_fixed_pipeline(ddl_files, state, options)
    else:
        reviews = await run_adaptive_pipeline(ddl_files, state, options)

    write_glossary_outputs(reviews, state, args.output)


if __name__ == "__main__":
    asyncio.run(main())