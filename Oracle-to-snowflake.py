"""
Native Claude Agent SDK Oracle to Snowflake Syntax Converter & Unit Testing Orchestrator
========================================================================================
7-stage multi-agent orchestration pipeline that reads every Oracle SQL file inside a
folder (default: ./ddl_files), converts each one to Snowflake SQL, generates Snowflake
unit tests, and produces a validation report — entirely through Claude Agent SDK
subagents. There is NO static/regex conversion engine: every interpretive step (object
discovery, dependency inference, type/function mapping, test generation, scoring) is
performed dynamically by an LLM subagent based on each file's actual content, so the
pipeline behaves correctly for any Oracle script, not a hard-coded sample.

Multiple files are migrated CONCURRENTLY (bounded by --concurrency) rather than one at a
time, since each file's migration is independent. Per-file output goes to its own
subfolder under oracle_snowflake_output/, plus a top-level migration_summary covering
the whole batch.

    S1: Agentic Loop         - multi-turn SDK generator loop using query() (one per file)
    S2: Orchestration        - LLM coordinator dynamically delegating to 4 subagents
    S3: Context Passing      - typed dataclasses populated ONLY from real subagent output
    S4: Step Enforcement     - state-gated PreToolUse hooks enforcing stage order
    S5: Hooks                - PreToolUse/PostToolUse auditing that reads real tool output
    S6: Decomposition        - Fixed sequential vs Adaptive dependency-ordered instructions
    S7: Session State        - save/resume/fork/summarize, persisted from real agent output
========================================================================================

NOTE ON HOOK PAYLOAD SHAPE: the exact key the Agent SDK uses to expose a completed
subagent's result inside a PostToolUse hook's `input_data` can vary slightly between
claude-agent-sdk versions (e.g. "tool_response", "response", "result"). This script
tries all of the common shapes in `_extract_agent_response_text`. If your installed SDK
uses a different key, add it to `_RESPONSE_KEYS` below — do a `print(list(input_data.keys()))`
once inside `post_tool_hook` during a dry run to confirm.
"""

import argparse
import asyncio
import json
import logging
import os
import sys
import uuid
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Dict, List

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("OracleToSnowflakeOrchestrator")

if os.path.exists(".env"):
    with open(".env") as f:
        for line in f:
            if line.strip() and not line.startswith("#") and "=" in line:
                key, val = line.strip().split("=", 1)
                os.environ[key] = val.strip("'\"")

from claude_agent_sdk import (
    query,
    ClaudeAgentOptions,
    HookMatcher,
    HookContext,
    AssistantMessage,
    AgentDefinition,
)

# =============================================================================
# ANSI COLOR LOGGING UTILITIES (STAGE 5 HOOKS & AUDITING)
# =============================================================================
# Every log call is tagged by filename (not a shared global) so that concurrent
# per-file orchestration runs stay legible instead of stomping on each other's
# session-id label.

class Colors:
    BLUE = "\033[94m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    CYAN = "\033[96m"
    RED = "\033[91m"
    BOLD = "\033[1m"
    RESET = "\033[0m"


def log_master(tag: str, msg: str):
    print(f"\n{Colors.BLUE}{Colors.BOLD}[MASTER] [{tag}] {msg}{Colors.RESET}")


def log_subagent(tag: str, msg: str):
    print(f"  {Colors.YELLOW}[DELEGATION] [{tag}] {msg}{Colors.RESET}")


def log_hook(tag: str, msg: str):
    print(f"{Colors.CYAN}[HOOK] [{tag}] {msg}{Colors.RESET}")


def log_success(tag: str, msg: str):
    print(f"\n{Colors.GREEN}{Colors.BOLD}[SUCCESS] [{tag}] {msg}{Colors.RESET}")


def log_warning(tag: str, msg: str):
    print(f"{Colors.RED}[WARNING] [{tag}] {msg}{Colors.RESET}")


# =============================================================================
# S3 — CONTEXT PASSING: TYPED HANDOFF DATA SCHEMAS
# =============================================================================
# These are populated exclusively from parsed JSON returned by the subagents.
# Nothing here is ever filled in by a local regex/rule engine.

@dataclass
class OracleToSnowflakeState:
    session_id: str
    input_file_path: str = ""
    output_subdir: str = ""  # per-file output folder name, e.g. the file's stem
    parsed_oracle: Dict[str, Any] = field(default_factory=dict)        # object_name -> {object_type, raw_oracle_sql, dependencies}
    converted_snowflake: Dict[str, Any] = field(default_factory=dict)  # object_name -> {snowflake_sql, conversion_notes, warning_flags}
    unit_tests: Dict[str, List[Any]] = field(default_factory=dict)     # object_name -> [test dicts]
    validation_report: Dict[str, Any] = field(default_factory=dict)


def _tag(state: OracleToSnowflakeState) -> str:
    """Human-readable log tag for this state — filename if known, else short session id."""
    if state.input_file_path:
        return Path(state.input_file_path).name
    return state.session_id[:8]


# =============================================================================
# S7 — SESSION STATE & CHECKPOINT PERSISTENCE
# =============================================================================

def _output_dir(subdir: str = "") -> Path:
    base = Path("oracle_snowflake_output")
    return (base / subdir) if subdir else base


def save_state_to_disk(state: OracleToSnowflakeState) -> None:
    path = _output_dir(state.output_subdir) / f"state_{state.session_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "session_id": state.session_id,
                "input_file_path": state.input_file_path,
                "output_subdir": state.output_subdir,
                "parsed_oracle": state.parsed_oracle,
                "converted_snowflake": state.converted_snowflake,
                "unit_tests": state.unit_tests,
                "validation_report": state.validation_report,
            },
            f,
            indent=2,
        )
    log_success(_tag(state), f"[S7] Saved checkpoint to: {path}")


def load_state_from_disk(session_id: str, subdir: str = "") -> OracleToSnowflakeState:
    path = _output_dir(subdir) / f"state_{session_id}.json"
    if not path.exists():
        log_warning(session_id[:8], f"No existing checkpoint found at {path}, initiating empty state.")
        return OracleToSnowflakeState(session_id=session_id, output_subdir=subdir)
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    state = OracleToSnowflakeState(
        session_id=data.get("session_id", session_id),
        input_file_path=data.get("input_file_path", ""),
        output_subdir=data.get("output_subdir", subdir),
        parsed_oracle=data.get("parsed_oracle", {}),
        converted_snowflake=data.get("converted_snowflake", {}),
        unit_tests=data.get("unit_tests", {}),
        validation_report=data.get("validation_report", {}),
    )
    log_success(_tag(state), f"[S7] Loaded state checkpoint from: {path}")
    return state


# =============================================================================
# JSON EXTRACTION UTILITY (parsing subagent output — not a conversion engine)
# =============================================================================

def extract_json_data(text: str) -> Any:
    code_block_match = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL)
    if code_block_match:
        try:
            return json.loads(code_block_match.group(1).strip())
        except Exception:
            pass

    first_brace, last_brace = text.find("{"), text.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        try:
            return json.loads(text[first_brace:last_brace + 1])
        except Exception:
            pass

    first_bracket, last_bracket = text.find("["), text.rfind("]")
    if first_bracket != -1 and last_bracket != -1 and last_bracket > first_bracket:
        try:
            return json.loads(text[first_bracket:last_bracket + 1])
        except Exception:
            pass

    raise ValueError("No valid JSON object or array found in output text.")


_RESPONSE_KEYS = ("tool_response", "response", "result", "tool_result")


def _blocks_to_text(blocks: Any) -> str:
    if isinstance(blocks, str):
        return blocks
    parts: List[str] = []
    if isinstance(blocks, list):
        for b in blocks:
            if isinstance(b, dict) and b.get("type") == "text":
                parts.append(b.get("text", ""))
            elif hasattr(b, "text"):
                parts.append(getattr(b, "text", "") or "")
    elif isinstance(blocks, dict):
        if "text" in blocks:
            parts.append(blocks["text"])
        elif "content" in blocks:
            return _blocks_to_text(blocks["content"])
    return "\n".join(p for p in parts if p)


def _extract_agent_response_text(input_data: Dict[str, Any]) -> str:
    """Best-effort extraction of a completed subagent's raw text output from a
    PostToolUse hook payload. See module docstring re: SDK version differences."""
    for key in _RESPONSE_KEYS:
        candidate = input_data.get(key)
        if candidate:
            text = _blocks_to_text(candidate)
            if text:
                return text
    return ""


# =============================================================================
# S2 — SPECIALIZED AGENT DEFINITIONS (SUBAGENTS)
# =============================================================================

ORACLE_SQL_PARSER_AGENT = AgentDefinition(
    description="Parses an entire Oracle SQL script, identifies every DDL/DML construct, sequences, views, and PL/SQL blocks.",
    prompt=(
        "You are an Oracle Database Migration Parser Specialist. You will be given the FULL text of an "
        "Oracle SQL script. Read it carefully and identify every database object it defines or manipulates: "
        "sequences, tables, triggers, views, procedures/functions, and any standalone DML statements. "
        "For each object, extract its exact raw Oracle SQL text verbatim, its dependencies (e.g. foreign "
        "keys, tables referenced by a view, tables a trigger fires on), and any notable attributes "
        "(data types used, constraints, etc). Do not invent objects that are not present in the script, "
        "and do not omit any that are.\n"
        "Respond ONLY with a JSON object matching:\n"
        '{"total_objects": int, "objects": {"<object_name>": {"object_type": str, '
        '"object_name": str, "raw_oracle_sql": str, "dependencies": [str], "attributes": {}}}}'
    ),
    tools=[],
)

SNOWFLAKE_SYNTAX_CONVERTER_AGENT = AgentDefinition(
    description="Translates a single Oracle SQL object's DDL/DML into valid Snowflake SQL dialect.",
    prompt=(
        "You are a Snowflake SQL Conversion Specialist. You will be given the raw Oracle SQL for exactly "
        "one database object (its name and type will be given too). Convert it to valid, idiomatic "
        "Snowflake SQL:\n"
        "1. Map Oracle types appropriately (e.g. VARCHAR2 -> VARCHAR, DATE -> TIMESTAMP_NTZ where the "
        "column stores a time-of-day, CLOB -> VARCHAR, etc) based on how the column is actually used.\n"
        "2. Replace Oracle built-ins with Snowflake equivalents (SYSDATE/SYSTIMESTAMP -> CURRENT_TIMESTAMP(), "
        "NVL/DECODE preserved as Snowflake supports them natively, etc).\n"
        "3. Convert any Oracle legacy `(+)` outer-join syntax to ANSI LEFT/RIGHT OUTER JOIN, restructuring "
        "the FROM/WHERE clause as needed.\n"
        "4. Snowflake has no DML triggers or PL/SQL — if the object is a TRIGGER, comment out the original "
        "body and propose a concrete Snowflake-native replacement (IDENTITY/SEQUENCE default, or a "
        "Stream+Task pipeline) tailored to what the trigger actually does. If it is a PROCEDURE, rewrite it "
        "as a Snowflake Scripting stored procedure that preserves the original logic and parameters — do "
        "not substitute a generic/unrelated procedure body.\n"
        "Respond ONLY with a JSON object matching:\n"
        '{"object_name": str, "object_type": str, "snowflake_sql": str, "conversion_notes": [str], "warning_flags": [str]}'
    ),
    tools=[],
)

UNIT_TEST_GENERATOR_AGENT = AgentDefinition(
    description="Generates automated Snowflake SQL unit tests for one converted object.",
    prompt=(
        "You are a Snowflake Data Quality & Test Engineer. You will be given the converted Snowflake SQL "
        "for one object (name and type included). Generate SQL unit test cases/assertions appropriate to "
        "that specific object — existence checks, nullability/constraint checks, sequence value checks, "
        "view compilation checks, or procedure invocation checks — based on what the SQL actually contains, "
        "not a generic template.\n"
        "Respond ONLY with a JSON array matching:\n"
        '[{"test_id": str, "target_object": str, "test_type": str, "test_description": str, '
        '"sql_assertion": str, "expected_result": str}]'
    ),
    tools=[],
)

VALIDATION_REVIEWER_AGENT = AgentDefinition(
    description="Audits conversion quality across all objects, computes a compatibility score, and produces the final report.",
    prompt=(
        "You are the Lead Database Migration Quality Reviewer. You will be given the full set of parsed "
        "Oracle objects, their converted Snowflake SQL, and the generated unit test suites for the whole "
        "migration. Evaluate the conversion quality object by object, compute an overall conversion "
        "compatibility score (0-100, reflecting real issues you find — do not default to a fixed number), "
        "list any unconverted or degraded features, and specify concrete manual review items.\n"
        "Respond ONLY with a JSON object matching:\n"
        '{"overall_compatibility_score": float, "total_objects": int, "converted_objects": int, '
        '"warning_count": int, "unconverted_features": [str], "manual_review_items": [str]}'
    ),
    tools=[],
)


# =============================================================================
# S4 + S5 — HOOK AUDITING AND STEP ENFORCEMENT GATING
# =============================================================================

def make_gate_hook(state: OracleToSnowflakeState):
    async def gate_hook(input_data: Dict[str, Any], tool_use_id: Optional[str], context: HookContext) -> Dict[str, Any]:
        """S4/S5: PreToolUse hook enforcing stage pre-requisites and workflow order."""
        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})

        if tool_name == "Agent":
            subagent = tool_input.get("subagent_type") or tool_input.get("agent") or "unknown"
            desc = tool_input.get("description", "")

            if subagent == "snowflake-syntax-converter" and not state.parsed_oracle:
                log_warning(_tag(state), "[S4] Gate Blocked: snowflake-syntax-converter called before oracle-sql-parser produced results.")
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": "GATED: Oracle script must be parsed before any object is converted.",
                    }
                }
            if subagent == "unit-test-generator" and not state.converted_snowflake:
                log_warning(_tag(state), "[S4] Gate Blocked: unit-test-generator called before any Snowflake conversion completed.")
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": "GATED: At least one object must be converted before generating unit tests.",
                    }
                }
            if subagent == "validation-reviewer" and not state.unit_tests:
                log_warning(_tag(state), "[S4] Gate Blocked: validation-reviewer called before unit tests were generated.")
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": "GATED: Unit tests must exist before compiling the validation report.",
                    }
                }

            log_hook(_tag(state), f"[S4/S5] Initiating Subagent Task: '{subagent}'")
            log_subagent(_tag(state), f"[S2] Subagent Target: {subagent} — {desc}")

        return {}
    return gate_hook


def make_post_tool_hook(state: OracleToSnowflakeState):
    async def post_tool_hook(input_data: Dict[str, Any], tool_use_id: Optional[str], context: HookContext) -> Dict[str, Any]:
        """S5/S7: PostToolUse hook that reads the SUBAGENT'S ACTUAL RESPONSE and
        merges it into state. No object is ever marked converted/tested unless its
        real JSON payload was received and parsed here."""
        if input_data.get("tool_name") != "Agent":
            return {}

        tool_input = input_data.get("tool_input", {})
        subagent = tool_input.get("subagent_type") or tool_input.get("agent") or "unknown"

        raw_text = _extract_agent_response_text(input_data)
        if not raw_text:
            log_warning(_tag(state), f"[S5/S7] No response text captured from subagent '{subagent}' — state NOT updated "
                        f"(check _RESPONSE_KEYS against your installed claude-agent-sdk's hook payload shape).")
            return {}

        try:
            payload = extract_json_data(raw_text)
        except Exception as e:
            log_warning(_tag(state), f"[S5/S7] Could not parse JSON from '{subagent}' response: {e}")
            return {}

        if subagent == "oracle-sql-parser":
            objects = payload.get("objects", {}) if isinstance(payload, dict) else {}
            state.parsed_oracle.update(objects)
            log_success(_tag(state), f"[S7] Captured {len(objects)} parsed object(s) from oracle-sql-parser.")

        elif subagent == "snowflake-syntax-converter":
            item = payload if isinstance(payload, dict) else (payload[0] if payload else {})
            name = item.get("object_name")
            if name:
                state.converted_snowflake[name] = item
                log_success(_tag(state), f"[S7] Captured conversion for '{name}' from snowflake-syntax-converter.")

        elif subagent == "unit-test-generator":
            items = payload if isinstance(payload, list) else payload.get("tests", [])
            for t in items:
                target = t.get("target_object", "unknown")
                state.unit_tests.setdefault(target, []).append(t)
            log_success(_tag(state), f"[S7] Captured {len(items)} unit test(s) from unit-test-generator.")

        elif subagent == "validation-reviewer":
            state.validation_report = payload if isinstance(payload, dict) else {}
            log_success(_tag(state), "[S7] Captured validation report from validation-reviewer.")

        save_state_to_disk(state)
        return {}
    return post_tool_hook


# =============================================================================
# OUTPUT ARTIFACT WRITER — built ENTIRELY from real captured state
# =============================================================================

def write_output_artifacts(state: OracleToSnowflakeState, input_file: str) -> None:
    output_dir = _output_dir(state.output_subdir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if not state.converted_snowflake:
        log_warning(_tag(state), "No converted objects captured in state — skipping SQL/test artifact generation. "
                    "Check the orchestration log above and the hook payload shape.")
        return

    snowflake_script_path = output_dir / "snowflake_converted.sql"
    with open(snowflake_script_path, "w", encoding="utf-8") as f:
        f.write("-- Converted Snowflake target SQL\n")
        f.write(f"-- Source Oracle input: {input_file}\n")
        f.write(f"-- Session: {state.session_id}\n\n")
        for name, info in state.converted_snowflake.items():
            f.write(f"-- OBJECT: {name.upper()} ({info.get('object_type', '?')})\n")
            for note in info.get("conversion_notes", []):
                f.write(f"-- NOTE: {note}\n")
            for warn in info.get("warning_flags", []):
                f.write(f"-- WARNING: {warn}\n")
            f.write((info.get("snowflake_sql") or "-- (no SQL returned)") + "\n\n")
    log_success(_tag(state), f"Wrote Converted Snowflake SQL Script to: {snowflake_script_path}")

    unit_tests_path = output_dir / "snowflake_unit_tests.sql"
    with open(unit_tests_path, "w", encoding="utf-8") as f:
        f.write("-- Automated Snowflake unit test suite\n")
        f.write(f"-- Session: {state.session_id}\n\n")
        for target, tests in state.unit_tests.items():
            for t in tests:
                f.write(f"-- Test ID: {t.get('test_id')}\n")
                f.write(f"-- Description: {t.get('test_description')}\n")
                f.write(f"-- Expected Result: {t.get('expected_result')}\n")
                f.write(f"{t.get('sql_assertion')}\n\n")
    log_success(_tag(state), f"Wrote Automated Snowflake Unit Tests to: {unit_tests_path}")

    report = state.validation_report
    if not report:
        log_warning(_tag(state), "No validation report was captured from validation-reviewer — "
                    "writing conversion/test artifacts only, without a scored report.")

    report_json_path = output_dir / "conversion_validation_report.json"
    report_json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    log_success(_tag(state), f"Wrote Conversion Validation JSON Report to: {report_json_path}")

    report_md_path = output_dir / "conversion_validation_report.md"
    with open(report_md_path, "w", encoding="utf-8") as f:
        f.write("# Oracle to Snowflake Syntax Conversion & Unit Testing Report\n\n")
        f.write(f"**Input Script**: `{input_file}`\n")
        f.write(f"**Session ID**: `{state.session_id}`\n")
        if report:
            f.write(f"**Overall Compatibility Score**: **{report.get('overall_compatibility_score', 'N/A')}%**\n\n")
        else:
            f.write("**Overall Compatibility Score**: _not available — validation-reviewer did not return a report_\n\n")

        f.write("## Converted Database Objects\n\n")
        f.write("| Object Name | Object Type | Warnings |\n")
        f.write("| --- | --- | --- |\n")
        for name, info in state.converted_snowflake.items():
            warn_str = ", ".join(info.get("warning_flags", [])) or "None"
            f.write(f"| `{name}` | `{info.get('object_type', '?')}` | {warn_str} |\n")
        f.write("\n")

        f.write("## Automated Unit Test Cases\n\n")
        f.write("| Test ID | Target Object | Test Type | SQL Assertion |\n")
        f.write("| --- | --- | --- | --- |\n")
        for target, tests in state.unit_tests.items():
            for t in tests:
                f.write(f"| `{t.get('test_id')}` | `{t.get('target_object')}` | `{t.get('test_type')}` | `{t.get('sql_assertion')}` |\n")
        f.write("\n")

        if report.get("unconverted_features"):
            f.write("## Unconverted / Degraded Features\n\n")
            for item in report["unconverted_features"]:
                f.write(f"- {item}\n")
            f.write("\n")

        if report.get("manual_review_items"):
            f.write("## Manual Review Items\n\n")
            for item in report["manual_review_items"]:
                f.write(f"- {item}\n")
    log_success(_tag(state), f"Wrote Conversion Validation Markdown Report to: {report_md_path}")


# =============================================================================
# ORCHESTRATION PIPELINE (MASTER COORDINATOR LOOP) — fully dynamic, agent-driven
# =============================================================================

async def run_master_orchestrator(
    input_file: str,
    mode: str,
    state: OracleToSnowflakeState,
    options_extra: Dict[str, Any] = {},
    output_subdir: Optional[str] = None,
) -> None:
    state.input_file_path = input_file
    state.output_subdir = output_subdir if output_subdir is not None else Path(input_file).stem
    tag = _tag(state)

    if not os.path.exists(input_file):
        raise FileNotFoundError(f"Oracle input script not found at '{input_file}'")

    with open(input_file, "r", encoding="utf-8") as f:
        raw_script_text = f.read()

    if mode == "fixed":
        log_master(tag, "[S6: Decomposition] Pipeline Mode: FIXED (Sequential Processing)")
        mode_instructions = (
            "Operate in FIXED Mode. First delegate the ENTIRE raw script below to "
            "'oracle-sql-parser' to discover every object it contains. Then, for EACH object "
            "returned, delegate one 'snowflake-syntax-converter' call passing that object's "
            "name, type, and raw_oracle_sql. Then, for EACH converted object, delegate one "
            "'unit-test-generator' call passing its converted SQL. Process objects strictly "
            "in the order the parser returned them. Finally, once every object has been "
            "converted and tested, delegate a single 'validation-reviewer' call passing the "
            "full parsed/converted/test data."
        )
    else:
        log_master(tag, "[S6: Decomposition] Pipeline Mode: ADAPTIVE (Dependency-Ordered Migration)")
        mode_instructions = (
            "Operate in ADAPTIVE Mode. First delegate the ENTIRE raw script below to "
            "'oracle-sql-parser' to discover every object and its dependencies. Then order "
            "the remaining work by dependency: objects with no dependencies (typically "
            "sequences and base tables) first, then objects that depend on them, then views "
            "and procedures last. For each object in that order, delegate one "
            "'snowflake-syntax-converter' call and then one 'unit-test-generator' call. When "
            "two or more objects at the same dependency level have no relationship to each "
            "other, issue their subagent calls together in the same turn (multiple tool_use "
            "blocks) rather than one at a time, to speed up the migration. Finally, once "
            "every object has been converted and tested, delegate a single "
            "'validation-reviewer' call passing the full parsed/converted/test data."
        )

    coordinator_prompt = (
        "You are the Master Oracle to Snowflake Migration Coordinator. Your task is to "
        "orchestrate the full migration of the Oracle SQL script below into Snowflake SQL, "
        "using ONLY the Agent tool to delegate to your four subagents: 'oracle-sql-parser', "
        "'snowflake-syntax-converter', 'unit-test-generator', and 'validation-reviewer'. "
        "You must not write or convert any SQL yourself — every conversion, test, and score "
        "must come from the appropriate subagent's response.\n\n"
        f"{mode_instructions}\n\n"
        "Once the validation-reviewer has responded, output its JSON report as your final "
        "message, in a single JSON code block, with no other content.\n\n"
        "=== RAW ORACLE SQL SCRIPT ===\n"
        f"{raw_script_text}\n"
        "=== END OF SCRIPT ==="
    )

    options = ClaudeAgentOptions(
        system_prompt=(
            "You are the Master Oracle to Snowflake Migration Coordinator. You delegate all "
            "parsing, conversion, test generation, and validation work to four specialized "
            "subagents via the Agent tool — you never perform those steps yourself."
        ),
        allowed_tools=["Agent"],
        agents={
            "oracle-sql-parser": ORACLE_SQL_PARSER_AGENT,
            "snowflake-syntax-converter": SNOWFLAKE_SYNTAX_CONVERTER_AGENT,
            "unit-test-generator": UNIT_TEST_GENERATOR_AGENT,
            "validation-reviewer": VALIDATION_REVIEWER_AGENT,
        },
        hooks={
            "PreToolUse": [HookMatcher(hooks=[make_gate_hook(state)])],
            "PostToolUse": [HookMatcher(hooks=[make_post_tool_hook(state)])],
        },
        **options_extra,
    )

    log_master(tag, "[S1: Agentic Loop] [S2: Orchestration] Starting Native Claude Agent SDK Orchestration loop...")

    collected_text = ""
    async for message in query(prompt=coordinator_prompt, options=options):
        msg_type = type(message).__name__

        if msg_type == "AssistantMessage":
            for block in message.content:
                block_type = getattr(block, "type", type(block).__name__)
                if block_type == "ThinkingBlock":
                    log_master(tag, "Coordinator is planning/thinking...")
                elif block_type == "TextBlock" and getattr(block, "text", None):
                    collected_text += block.text
                    try:
                        print(f"{Colors.BLUE}[{tag}] {block.text}{Colors.RESET}", end="", flush=True)
                    except UnicodeEncodeError:
                        enc = sys.stdout.encoding or "utf-8"
                        safe = block.text.encode(enc, errors="replace").decode(enc, errors="replace")
                        print(f"{Colors.BLUE}[{tag}] {safe}{Colors.RESET}", end="", flush=True)
        elif msg_type == "ResultMessage":
            state.session_id = message.session_id
            save_state_to_disk(state)
            if message.is_error:
                log_warning(tag, f"Orchestration session failed: {message.subtype}")
            else:
                log_success(tag, f"Orchestration completed successfully! Session ID: {message.session_id}")

    if not state.validation_report and collected_text:
        try:
            state.validation_report = extract_json_data(collected_text)
        except Exception:
            pass

    write_output_artifacts(state, input_file)


# =============================================================================
# BATCH MODE — discover every .sql file in a folder and migrate them concurrently
# =============================================================================

def discover_sql_files(input_dir: str) -> List[Path]:
    p = Path(input_dir)
    if not p.exists() or not p.is_dir():
        raise FileNotFoundError(f"Input directory not found: '{input_dir}'")
    files = sorted({*p.glob("*.sql"), *p.glob("*.SQL")}, key=lambda x: x.name.lower())
    if not files:
        raise FileNotFoundError(f"No .sql files found in '{input_dir}'")
    return files


async def process_all_files(files: List[Path], mode: str, concurrency: int) -> Dict[str, Any]:
    semaphore = asyncio.Semaphore(max(1, concurrency))
    results: Dict[str, Any] = {}

    async def _run_one(f: Path):
        async with semaphore:
            session_id = str(uuid.uuid4())
            state = OracleToSnowflakeState(session_id=session_id, input_file_path=str(f), output_subdir=f.stem)
            started = time.monotonic()
            log_master(f.name, f"=== Starting migration (session {session_id[:8]}) ===")
            try:
                await run_master_orchestrator(
                    input_file=str(f), mode=mode, state=state, options_extra={}, output_subdir=f.stem
                )
                results[f.name] = {
                    "session_id": session_id,
                    "status": "completed",
                    "overall_compatibility_score": state.validation_report.get("overall_compatibility_score"),
                    "objects_converted": len(state.converted_snowflake),
                    "duration_seconds": round(time.monotonic() - started, 1),
                    "output_dir": str(_output_dir(f.stem)),
                }
            except Exception as e:
                log_warning(f.name, f"Migration FAILED: {e}")
                results[f.name] = {
                    "session_id": session_id,
                    "status": "error",
                    "error": str(e),
                    "duration_seconds": round(time.monotonic() - started, 1),
                }

    await asyncio.gather(*[_run_one(f) for f in files])
    return results


def write_migration_summary(results: Dict[str, Any]) -> None:
    output_dir = _output_dir()
    output_dir.mkdir(parents=True, exist_ok=True)

    summary_json_path = output_dir / "migration_summary.json"
    summary_json_path.write_text(json.dumps(results, indent=2), encoding="utf-8")

    summary_md_path = output_dir / "migration_summary.md"
    with open(summary_md_path, "w", encoding="utf-8") as f:
        f.write("# Oracle to Snowflake Batch Migration Summary\n\n")
        f.write(f"Files processed: {len(results)}\n\n")
        f.write("| File | Status | Score | Objects | Duration (s) | Output |\n")
        f.write("| --- | --- | --- | --- | --- | --- |\n")
        for name, r in results.items():
            if r["status"] == "completed":
                f.write(
                    f"| `{name}` | ✅ completed | {r.get('overall_compatibility_score', 'N/A')} | "
                    f"{r.get('objects_converted', 0)} | {r.get('duration_seconds')} | `{r.get('output_dir')}` |\n"
                )
            else:
                f.write(f"| `{name}` | ❌ error | — | — | {r.get('duration_seconds')} | {r.get('error')} |\n")
    log_success("batch", f"Wrote batch migration summary to: {summary_md_path}")


# =============================================================================
# ENTRY POINT
# =============================================================================

async def main() -> None:
    parser = argparse.ArgumentParser(description="Run Native Claude SDK Oracle to Snowflake Conversion Orchestrator.")
    parser.add_argument("--input-dir", type=str, default="ddl_files", help="Folder containing Oracle .sql files to migrate (default: ddl_files)")
    parser.add_argument("--input", type=str, help="Path to a single Oracle SQL file (overrides --input-dir; enables --resume/--fork)")
    parser.add_argument("--mode", choices=["fixed", "adaptive"], default="fixed", help="Pipeline decomposition mode")
    parser.add_argument("--concurrency", type=int, default=4, help="Max number of files migrated in parallel in batch mode (default: 4)")
    parser.add_argument("--resume", type=str, help="Resume an existing single-file session by ID")
    parser.add_argument("--fork", type=str, help="Fork an existing single-file session by ID")
    parser.add_argument("--summarize", type=str, help="Summarize session state by ID")
    args = parser.parse_args()

    if args.summarize:
        log_master(args.summarize[:8], f"Summarizing session state for: {args.summarize}")
        options = ClaudeAgentOptions(resume=args.summarize)
        async for message in query(prompt="Provide a brief summary of the Oracle to Snowflake conversion steps executed in this session.", options=options):
            if isinstance(message, AssistantMessage):
                for block in message.content:
                    if hasattr(block, "text") and block.text:
                        print(block.text, end="")
        print("\n")
        return

    # Single-file mode: explicit --input, or --resume/--fork of a prior single-file session.
    if args.input or args.resume or args.fork:
        input_file = args.input or "sample_oracle_input.sql"
        extra_options: Dict[str, Any] = {}
        subdir = Path(input_file).stem

        if args.resume:
            session_id = args.resume
            extra_options["resume"] = session_id
            state = load_state_from_disk(session_id, subdir=subdir)
        elif args.fork:
            session_id = args.fork
            extra_options["resume"] = session_id
            extra_options["fork_session"] = True
            state = load_state_from_disk(session_id, subdir=subdir)
        else:
            session_id = str(uuid.uuid4())
            state = OracleToSnowflakeState(session_id=session_id, output_subdir=subdir)

        await run_master_orchestrator(input_file=input_file, mode=args.mode, state=state, options_extra=extra_options, output_subdir=subdir)
        return

    # Batch mode (default): every .sql file under --input-dir, migrated concurrently.
    files = discover_sql_files(args.input_dir)
    log_master("batch", f"Found {len(files)} .sql file(s) in '{args.input_dir}': {', '.join(f.name for f in files)}")
    log_master("batch", f"Migrating with concurrency={args.concurrency}, mode={args.mode}")

    batch_started = time.monotonic()
    results = await process_all_files(files, args.mode, args.concurrency)
    write_migration_summary(results)

    completed = sum(1 for r in results.values() if r["status"] == "completed")
    log_success("batch", f"Batch finished in {round(time.monotonic() - batch_started, 1)}s — "
                f"{completed}/{len(results)} file(s) completed successfully.")


if __name__ == "__main__":
    asyncio.run(main())