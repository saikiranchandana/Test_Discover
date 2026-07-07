import os
import sys
import json
import time
import uuid
import copy
import re
from dataclasses import dataclass, field, asdict
from typing import List, Dict, Any, Tuple, Optional

# ================================================================================
# COLORFUL CONSOLE LOGGER FOR DETAILED STEP TRACING
# ================================================================================
def log_step(step: str, message: str, status: str = "INFO"):
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    status_colors = {
        "INFO": "\033[94m[INFO]\033[0m",       # Blue
        "SUCCESS": "\033[92m[SUCCESS]\033[0m", # Green
        "WARN": "\033[93m[WARNING]\033[0m",    # Yellow
        "ERROR": "\033[91m[ERROR]\033[0m",     # Red
        "GATE": "\033[95m[GATEKEEPER]\033[0m"  # Magenta
    }
    color = status_colors.get(status, f"[{status}]")
    print(f"[{timestamp}] {color} [{step}] {message}")
    sys.stdout.flush()

# Load environment variables if .env exists
ENV_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
if os.path.exists(ENV_PATH):
    log_step("SYSTEM", f"Loading environment variables from: {ENV_PATH}", "INFO")
    with open(ENV_PATH) as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                parts = line.strip().split("=", 1)
                if len(parts) == 2:
                    os.environ[parts[0]] = parts[1].strip("'\"")

# Check and enforce database driver dependencies
try:
    import psycopg2
    PSYCOPG2_AVAILABLE = True
except ImportError:
    PSYCOPG2_AVAILABLE = False
    log_step("SYSTEM", "psycopg2 library not found. PostgreSQL/Supabase connections will fail unless installed.", "WARN")

try:
    import anthropic
    ANTHROPIC_AVAILABLE = True
except ImportError:
    ANTHROPIC_AVAILABLE = False
    log_step("SYSTEM", "anthropic library not found. LLM agent calls will fail unless installed.", "WARN")


# ================================================================================
# S3: TYPED CONTEXT & STATE (CONTEXT PASSING)
# ================================================================================
@dataclass
class TableQualityReport:
    """
    S3: Typed data structure representing quality audit results for a specific table.
    Enforces data schemas and structure across sub-agent and orchestrator boundaries.
    """
    table_name: str
    row_count: int = 0
    null_violations: Dict[str, int] = field(default_factory=dict)
    format_violations: Dict[str, int] = field(default_factory=dict)
    range_violations: Dict[str, int] = field(default_factory=dict)
    duplicate_count: int = 0
    foreign_key_violations: int = 0
    is_clean: bool = True

@dataclass
class SubAgentResult:
    """
    S3: Typed result structure from an individual sub-agent.
    """
    agent_name: str
    success: bool
    data: Dict[str, Any] = field(default_factory=dict)
    error_message: Optional[str] = None
    execution_time_ms: float = 0.0

@dataclass
class OrchestrationContext:
    """
    S3: Global context object that holds the pipeline execution state.
    Passed between sub-agents and coordinator to maintain structured state.
    """
    session_id: str
    target_tables: List[str] = field(default_factory=list)
    schema_verified: bool = False
    schemas_audited: Dict[str, Any] = field(default_factory=dict)
    profiling_completed: bool = False
    anomaly_scan_completed: bool = False
    reconciliation_completed: bool = False
    manager_approval_granted: bool = False
    remediations_applied: int = 0
    table_reports: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    action_log: List[str] = field(default_factory=list)
    error_message: Optional[str] = None
    last_error: Optional[str] = None
    max_turns: int = 12
    current_turn: int = 0

    def log_event(self, source: str, message: str):
        timestamp = time.strftime("%H:%M:%S")
        log_msg = f"[{timestamp}] [{source}] {message}"
        self.action_log.append(log_msg)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OrchestrationContext":
        return cls(**data)


class GateViolationError(Exception):
    """Exception raised when a programmatic workflow gate (S4) is violated."""
    pass


# ================================================================================
# DATABASE LINK (FORCED PSQL/SUPABASE DB CONNECTION)
# ================================================================================
class DBConnection:
    """
    Database connector specifically tailored for Supabase PostgreSQL.
    Mock fallback systems have been completely disabled.
    """
    def __init__(self, connection_string: str):
        if not connection_string:
            raise ValueError("[DB_LINK] Error: A valid PostgreSQL connection string must be provided. Mock databases are disabled.")
        if not PSYCOPG2_AVAILABLE:
            raise ImportError("[DB_LINK] Error: 'psycopg2' is not installed. Please run 'pip install psycopg2-binary' to connect to PostgreSQL/Supabase.")
        self.connection_string = connection_string
        self.conn = None
        self._initialize_connection()

    def _initialize_connection(self):
        try:
            log_step("DB_LINK", "Initializing Supabase connection parsing...", "INFO")
            dsn = self.clean_postgres_url(self.connection_string)
            self.conn = psycopg2.connect(dsn)
            # Ensure autocommit is off for transaction control
            self.conn.autocommit = False
            log_step("DB_LINK", "Successfully established live connection to Supabase PostgreSQL.", "SUCCESS")
        except Exception as e:
            log_step("DB_LINK", f"Connection failed: {e}", "ERROR")
            raise ConnectionError(f"[DB_LINK] Error: Failed to connect to Supabase PostgreSQL: {e}")

    def clean_postgres_url(self, url: str) -> str:
        """Sanitizes raw Postgres URLs to robust flat keyword-value DSNs."""
        url = url.strip()
        if url.startswith("jdbc:"):
            url = url[5:]
        if url.startswith("postgresql://"):
            url = url[13:]
        elif url.startswith("postgres://"):
            url = url[11:]

        query_params = {}
        if "?" in url:
            url, query_str = url.split("?", 1)
            for pair in query_str.split("&"):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    query_params[k] = v

        user = query_params.get("user")
        password = query_params.get("password")

        if "@" in url:
            credentials, host_db = url.rsplit("@", 1)
            if ":" in credentials:
                user, password = credentials.split(":", 1)
            else:
                user = credentials
            url = host_db
        else:
            host_db = url

        port = 5432
        dbname = "postgres"

        if "/" in host_db:
            host_port, dbname = host_db.split("/", 1)
        else:
            host_port = host_db

        if ":" in host_port:
            host, port_str = host_port.split(":", 1)
            try:
                port = int(port_str)
            except ValueError:
                host = host_port
        else:
            host = host_port

        dsn_parts = []
        if host: dsn_parts.append(f"host={host}")
        if port: dsn_parts.append(f"port={port}")
        if dbname: dsn_parts.append(f"dbname={dbname}")
        if user: dsn_parts.append(f"user={user}")
        if password:
            escaped_password = password.replace("\\", "\\\\").replace("'", "\\'")
            dsn_parts.append(f"password='{escaped_password}'")

        return " ".join(dsn_parts)

    def get_cursor(self):
        return self.conn.cursor()

    def commit(self):
        self.conn.commit()

    def rollback(self):
        try:
            self.conn.rollback()
        except Exception:
            pass


# ================================================================================
# S5: HOOKS & INTERCEPTION (SECURITY GUARDRAILS)
# ================================================================================
def pre_query_execution_hook(sql_query: str) -> Tuple[bool, str]:
    """
    S5 Hook Interceptor.
    Checks SQL queries before database execution to block destructive queries (blacklist)
    and automatically injects safety limits for non-limited queries.
    """
    cleaned = sql_query.strip().upper()
    log_step("S5_INTERCEPTOR", f"Inspecting SQL statement in transit: {sql_query[:80]}...", "INFO")
    
    # 1. Security Blacklist Interceptor
    destructive_keywords = ["DROP", "TRUNCATE", "DELETE", "ALTER TABLE"]
    for keyword in destructive_keywords:
        if re.search(rf"\b{keyword}\b", cleaned):
            log_step("S5_INTERCEPTOR", f"BLOCKED query containing prohibited operation: {keyword}", "ERROR")
            return False, f"BLOCKED: Query contains destructive operation '{keyword}'."
            
    # 2. Automated Safe Injection Guardrail
    if cleaned.startswith("SELECT") and "LIMIT" not in cleaned:
        stripped = sql_query.strip().rstrip(";")
        modified_query = f"{stripped} LIMIT 100;"
        log_step("S5_INTERCEPTOR", "Injecting safety 'LIMIT 100' constraint on raw select query.", "WARN")
        return True, modified_query
        
    return True, sql_query


# ================================================================================
# S4: STEP ENFORCEMENT (PROGRAMMATIC GATING)
# ================================================================================
def verify_remediation_gate(ctx: OrchestrationContext):
    """
    S4 Gating Check.
    Ensures mutating actions can only run if prerequisite steps have passed.
    Throws a GateViolationError if the rules are violated.
    """
    log_step("S4_GATEKEEPER", "Evaluating pipeline state against execution gates...", "GATE")
    
    # Prerequisite 1: Schema must have been verified
    if not ctx.schema_verified:
        log_step("S4_GATEKEEPER", "Gate Violation: Schema verification has not run.", "ERROR")
        raise GateViolationError("Gate Violation (S4): Cannot repair or mutate database state before schema verification passes.")
        
    # Prerequisite 2: Profiling and anomaly scan must have been completed
    if not ctx.profiling_completed or not ctx.anomaly_scan_completed:
        log_step("S4_GATEKEEPER", "Gate Violation: Profiling/Anomaly scan incomplete.", "ERROR")
        raise GateViolationError("Gate Violation (S4): Cannot execute database repairs before executing anomaly scans.")

    # Escalation check: Transactions is a critical table; writes require approval if high-risk anomalies are found
    has_critical_violations = False
    for table, report_dict in ctx.table_reports.items():
        if table == "transactions":
            report = TableQualityReport(**report_dict)
            if report.foreign_key_violations > 0 or len(report.range_violations) > 0:
                has_critical_violations = True
                
    if has_critical_violations and not ctx.manager_approval_granted:
        log_step("S4_GATEKEEPER", "Gate Violation: High-risk anomalies found in critical table 'transactions' but no manager approval exists.", "ERROR")
        raise GateViolationError(
            "Gate Violation (S4): High-risk anomalies found in CRITICAL table 'transactions'. "
            "Database mutations blocked until Manager Approval is granted."
        )
        
    log_step("S4_GATEKEEPER", "All gates cleared. Execution authorized.", "SUCCESS")


# ================================================================================
# S2: ORCHESTRATION (ISOLATED WORKER SUB-AGENTS)
# ================================================================================
class ListTablesSubAgent:
    """
    S2 Sub-Agent. Isolated logic to discover database tables.
    """
    @staticmethod
    def run(db: DBConnection) -> SubAgentResult:
        start_time = time.time()
        log_step("ListTablesAgent", "Retrieving table list from information schema...", "INFO")
        cursor = db.get_cursor()
        try:
            cursor.execute("""
                SELECT table_name 
                FROM information_schema.tables 
                WHERE table_schema = 'public'
            """)
            tables = [row[0] for row in cursor.fetchall()]
            execution_time = (time.time() - start_time) * 1000
            log_step("ListTablesAgent", f"Discovered tables in database: {tables}", "SUCCESS")
            return SubAgentResult(
                agent_name="ListTablesAgent",
                success=True,
                data={"tables": tables},
                execution_time_ms=execution_time
            )
        except Exception as e:
            db.rollback()
            log_step("ListTablesAgent", f"Failed to list tables: {e}", "ERROR")
            return SubAgentResult(
                agent_name="ListTablesAgent",
                success=False,
                error_message=str(e),
                execution_time_ms=(time.time() - start_time) * 1000
            )


class SchemaAuditSubAgent:
    """
    S2 Sub-Agent. Audits column structure and datatypes.
    """
    @staticmethod
    def run(db: DBConnection, table_name: str) -> SubAgentResult:
        start_time = time.time()
        log_step("SchemaAuditAgent", f"Auditing table schema for: {table_name}", "INFO")
        cursor = db.get_cursor()
        try:
            cursor.execute("""
                SELECT column_name, data_type, is_nullable
                FROM information_schema.columns
                WHERE table_name = %s AND table_schema = 'public'
            """, (table_name,))
            columns = {row[0]: {"type": row[1], "nullable": row[2] == "YES"} for row in cursor.fetchall()}
            execution_time = (time.time() - start_time) * 1000
            log_step("SchemaAuditAgent", f"Audited {len(columns)} columns in '{table_name}'.", "SUCCESS")
            return SubAgentResult(
                agent_name="SchemaAuditAgent",
                success=True,
                data={"table": table_name, "columns": columns},
                execution_time_ms=execution_time
            )
        except Exception as e:
            db.rollback()
            log_step("SchemaAuditAgent", f"Failed to audit schema for '{table_name}': {e}", "ERROR")
            return SubAgentResult(
                agent_name="SchemaAuditAgent",
                success=False,
                error_message=str(e),
                execution_time_ms=(time.time() - start_time) * 1000
            )


def make_json_serializable(obj):
    import decimal
    import datetime
    if isinstance(obj, dict):
        return {k: make_json_serializable(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [make_json_serializable(x) for x in obj]
    elif isinstance(obj, decimal.Decimal):
        return float(obj)
    elif isinstance(obj, (datetime.date, datetime.datetime)):
        return obj.isoformat()
    elif isinstance(obj, bytes):
        return obj.decode("utf-8", errors="ignore")
    return obj


class TableProfilerSubAgent:
    """
    S2 Sub-Agent. Dynamically profiles any table without hardcoded names:
    introspects columns, types, calculates distinct counts, null counts, min/max,
    and grabs a data sample to feed to the Rule Generator.
    """
    @staticmethod
    def run(db: DBConnection, table_name: str) -> SubAgentResult:
        start_time = time.time()
        log_step("ProfilerAgent", f"Starting data profiling for table: '{table_name}'", "INFO")
        cursor = db.get_cursor()
        
        try:
            # 1. Fetch column names and data types from information schema
            cursor.execute("""
                SELECT column_name, data_type, is_nullable
                FROM information_schema.columns
                WHERE table_name = %s AND table_schema = 'public'
            """, (table_name,))
            columns_info = cursor.fetchall()
            if not columns_info:
                return SubAgentResult("ProfilerAgent", False, error_message=f"Table '{table_name}' not found or has no columns.")
                
            columns = [col[0] for col in columns_info]
            types = {col[0]: col[1] for col in columns_info}
            nullables = {col[0]: col[2] == "YES" for col in columns_info}
            
            # 2. Get total row count
            cursor.execute(f"SELECT COUNT(*) FROM {table_name}")
            row_count = cursor.fetchone()[0]
            log_step("ProfilerAgent", f"Table '{table_name}' has {row_count} total rows.", "INFO")

            stats = {}
            sample_data = []

            if row_count > 0:
                # 3. Dynamic profiling queries for each column
                for col in columns:
                    col_type = types[col]
                    col_stats = {"null_count": 0, "distinct_count": 0}
                    
                    # Fetch null counts
                    cursor.execute(f"SELECT COUNT(*) FROM {table_name} WHERE {col} IS NULL")
                    col_stats["null_count"] = cursor.fetchone()[0]
                    
                    # Fetch distinct counts
                    cursor.execute(f"SELECT COUNT(DISTINCT {col}) FROM {table_name}")
                    col_stats["distinct_count"] = cursor.fetchone()[0]
                    
                    # If numeric (integer, numeric, real, double precision, etc.)
                    if any(num_t in col_type.lower() for num_t in ["int", "num", "real", "double", "prec", "dec"]):
                        cursor.execute(f"SELECT MIN({col}), MAX({col}), AVG({col}) FROM {table_name}")
                        min_val, max_val, avg_val = cursor.fetchone()
                        col_stats["min"] = float(min_val) if min_val is not None else None
                        col_stats["max"] = float(max_val) if max_val is not None else None
                        col_stats["avg"] = float(avg_val) if avg_val is not None else None
                    # If char/varchar
                    elif "char" in col_type.lower() or "text" in col_type.lower():
                        cursor.execute(f"SELECT MIN(LENGTH({col})), MAX(LENGTH({col})) FROM {table_name} WHERE {col} IS NOT NULL")
                        min_len, max_len = cursor.fetchone()
                        col_stats["min_length"] = min_len
                        col_stats["max_length"] = max_len
                        
                    stats[col] = col_stats
                    
                # 4. Fetch 5 sample rows for LLM context
                cursor.execute(f"SELECT * FROM {table_name} LIMIT 5")
                raw_samples = cursor.fetchall()
                for row in raw_samples:
                    sample_row = {}
                    for idx, val in enumerate(row):
                        col_name = columns[idx]
                        sample_row[col_name] = str(val) if hasattr(val, "isoformat") else val
                    sample_data.append(sample_row)

            execution_time = (time.time() - start_time) * 1000
            log_step("ProfilerAgent", f"Profiling complete for '{table_name}'.", "SUCCESS")
            
            return SubAgentResult(
                agent_name="ProfilerAgent",
                success=True,
                data={
                    "table_name": table_name,
                    "row_count": row_count,
                    "columns": columns,
                    "types": types,
                    "nullables": nullables,
                    "stats": stats,
                    "sample": sample_data
                },
                execution_time_ms=execution_time
            )
        except Exception as e:
            db.rollback()
            log_step("ProfilerAgent", f"Profiling failed for table '{table_name}': {e}", "ERROR")
            return SubAgentResult(
                agent_name="ProfilerAgent",
                success=False,
                error_message=str(e),
                execution_time_ms=(time.time() - start_time) * 1000
            )


class RuleGeneratorAgent:
    """
    S2 Sub-Agent. Uses the LLM to inspect the profiling data of any table
    and dynamically generate safety checks and validation rules without hardcoding.
    """
    @staticmethod
    def run(client: anthropic.Anthropic, model_name: str, profile: Dict[str, Any], error_context: Optional[str] = None) -> SubAgentResult:
        start_time = time.time()
        profile = make_json_serializable(profile)
        table_name = profile["table_name"]
        log_step("RuleGeneratorAgent", f"Generating dynamic quality rules for '{table_name}' using Claude...", "INFO")
        
        prompt = f"""You are an advanced database quality engineer. Analyze the following schema, statistics, and sample data for the table '{table_name}' in a Supabase PostgreSQL database:

Table: {table_name}
Total Rows: {profile["row_count"]}
Columns & Types: {json.dumps(profile["types"])}
Column Nullability: {json.dumps(profile["nullables"])}
Profiling Stats: {json.dumps(profile["stats"])}
Sample Records: {json.dumps(profile["sample"])}

Formulate a set of logical data quality validation rules to run on this table.
Identify the most critical columns that might contain errors (e.g. columns with NULL values, numeric fields that should be positive, status fields, email fields).
Limit your response to a maximum of 6 most critical rules for this table to prevent token limit truncation.

For each rule, output:
1. "column": Name of the column.
2. "rule_type": Must be exactly one of: "null_check", "min_value", "max_value", "format_regex", "enum_whitelist", "uniqueness", "length_check", "custom_sql_check".
3. "parameter": Value parameter for the rule. For example:
   - For "min_value" or "max_value", a numeric value.
   - For "format_regex", a valid PostgreSQL case-sensitive regex string (e.g. for email: "^[^@]+@[^@]+\\\\.[^@]+$" or country: "^[A-Z]{{2}}$").
   - For "enum_whitelist", a list of allowed values: ["VAL1", "VAL2"].
   - For "length_check", an integer representing expected string length.
   - For "custom_sql_check", a valid PostgreSQL SQL boolean expression that must evaluate to TRUE for correct rows (e.g. "unit_price >= cost_price" or "created_at <= updated_at").
   - For "null_check" or "uniqueness", set parameter to null (or None).
4. "description": Brief explanation of the rule's target.

Output ONLY a JSON array of rules, with no conversation, markdown wrapper or backticks.
Example Output Format:
[
  {{"column": "email", "rule_type": "format_regex", "parameter": "^[^@]+@[^@]+\\\\.[^@]+$", "description": "Valid email address format"}},
  {{"column": "unit_price", "rule_type": "custom_sql_check", "parameter": "unit_price >= cost_price", "description": "Unit price must be greater than or equal to cost price"}}
]
"""
        if error_context:
            prompt += f"\n\n⚠️ PREVIOUS ATTEMPT FAILED WITH ERROR:\n{error_context}\nPlease analyze the error above and fix the rules. Ensure all column names exist in the schema, parameters match types, and any regex is valid PostgreSQL syntax. Do not output the same failed rules. Output only the corrected JSON list."
        try:
            response = client.messages.create(
                model=model_name,
                max_tokens=2000,
                system="You are an expert SQL DBA who writes clean, correct, executable data validation rules. Output strict JSON only. Do not include markdown formatting or backticks around the JSON. Ensure all double quotes and backslashes inside JSON strings are escaped properly.",
                messages=[{"role": "user", "content": prompt}]
            )
            
            text_blocks = [block.text for block in response.content if hasattr(block, "text") and block.type == "text"]
            content = "".join(text_blocks).strip()
            
            # Robust extraction of the JSON array from the response content
            import re
            start = content.find('[')
            end = content.rfind(']')
            if start != -1 and end != -1 and end > start:
                content_cleaned = content[start:end+1]
            else:
                content_cleaned = content
                
            try:
                rules = json.loads(content_cleaned)
            except Exception as json_err:
                # Auto-repair unescaped backslashes (e.g., \. or \w or \d) which violate JSON standards
                fixed_content = re.sub(r'\\(?!["\\/bfnrtu])', r'\\\\', content_cleaned)
                try:
                    rules = json.loads(fixed_content)
                except Exception:
                    # Raise original exception if repair fallback fails
                    raise json_err
            
            execution_time = (time.time() - start_time) * 1000
            log_step("RuleGeneratorAgent", f"Generated {len(rules)} validation rules dynamically for table '{table_name}'.", "SUCCESS")
            return SubAgentResult(
                agent_name="RuleGeneratorAgent",
                success=True,
                data={"rules": rules},
                execution_time_ms=execution_time
            )
        except Exception as e:
            log_step("RuleGeneratorAgent", f"Rule generation failed: {e}", "ERROR")
            return SubAgentResult(
                agent_name="RuleGeneratorAgent",
                success=False,
                error_message=str(e),
                execution_time_ms=(time.time() - start_time) * 1000
            )


class DynamicExecutorSubAgent:
    """
    S2 Sub-Agent. Compiles dynamically generated JSON rules into SQL statements,
    executes them against the live Supabase database, and logs details.
    """
    @staticmethod
    def run(db: DBConnection, table_name: str, row_count: int, rules: List[Dict[str, Any]]) -> SubAgentResult:
        start_time = time.time()
        log_step("ExecutorAgent", f"Executing {len(rules)} compiled audits on '{table_name}'...", "INFO")
        cursor = db.get_cursor()
        
        report = TableQualityReport(table_name=table_name, row_count=row_count)
        
        try:
            for rule in rules:
                col = rule["column"]
                r_type = rule["rule_type"]
                param = rule.get("parameter")
                desc = rule.get("description", "")
                
                query = ""
                
                if r_type == "null_check":
                    query = f"SELECT COUNT(*) FROM {table_name} WHERE {col} IS NULL"
                elif r_type == "min_value":
                    query = f"SELECT COUNT(*) FROM {table_name} WHERE {col} < {param}"
                elif r_type == "max_value":
                    query = f"SELECT COUNT(*) FROM {table_name} WHERE {col} > {param}"
                elif r_type == "format_regex":
                    escaped_param = str(param).replace("'", "''")
                    query = f"SELECT COUNT(*) FROM {table_name} WHERE {col} IS NOT NULL AND {col} !~ '{escaped_param}'"
                elif r_type == "enum_whitelist":
                    escaped_vals = [f"'{str(v).replace(chr(39), chr(39)*2)}'" for v in param]
                    whitelist = ", ".join(escaped_vals)
                    query = f"SELECT COUNT(*) FROM {table_name} WHERE {col} IS NOT NULL AND {col} NOT IN ({whitelist})"
                elif r_type == "uniqueness":
                    query = f"SELECT COUNT(*) FROM (SELECT {col} FROM {table_name} WHERE {col} IS NOT NULL GROUP BY {col} HAVING COUNT(*) > 1) as dup"
                elif r_type == "length_check":
                    query = f"SELECT COUNT(*) FROM {table_name} WHERE {col} IS NOT NULL AND LENGTH({col}) != {param}"
                elif r_type == "custom_sql_check":
                    query = f"SELECT COUNT(*) FROM {table_name} WHERE {col} IS NOT NULL AND NOT ({param})"
                else:
                    log_step("ExecutorAgent", f"Skipping unsupported rule type: '{r_type}' on '{col}'", "WARN")
                    continue
                
                # Check with S5 Interceptor
                allowed, safe_query = pre_query_execution_hook(query)
                if not allowed:
                    log_step("ExecutorAgent", f"Interception hook blocked rule audit: {safe_query}", "WARN")
                    continue
                    
                cursor.execute(safe_query)
                violations = cursor.fetchone()[0]
                
                if violations > 0:
                    report.is_clean = False
                    log_step("ExecutorAgent", f"  [Anomaly] Rule '{desc}': Found {violations} violations in '{table_name}.{col}'.", "WARN")
                    
                    if r_type == "null_check":
                        report.null_violations[col] = violations
                    elif r_type in ["format_regex", "enum_whitelist", "length_check", "custom_sql_check"]:
                        report.format_violations[col] = violations
                    elif r_type in ["min_value", "max_value"]:
                        report.range_violations[col] = violations
                    elif r_type == "uniqueness":
                        report.duplicate_count = violations
                else:
                    log_step("ExecutorAgent", f"  [Pass] Rule '{desc}' on '{table_name}.{col}' cleared.", "SUCCESS")
            
            execution_time = (time.time() - start_time) * 1000
            return SubAgentResult(
                agent_name="ExecutorAgent",
                success=True,
                data={"report": asdict(report)},
                execution_time_ms=execution_time
            )
        except Exception as e:
            db.rollback()
            log_step("ExecutorAgent", f"Failed compiling/executing audits on '{table_name}': {e}", "ERROR")
            return SubAgentResult(
                agent_name="ExecutorAgent",
                success=False,
                error_message=str(e),
                execution_time_ms=(time.time() - start_time) * 1000
            )


class RemediationSubAgent:
    """
    S2 Sub-Agent. Repair data violations. Enforces S4 Gating internally.
    """
    @staticmethod
    def run(db: DBConnection, ctx: OrchestrationContext, action_type: str, table_name: str, column_name: str, target_val: Any = None) -> SubAgentResult:
        start_time = time.time()
        cursor = db.get_cursor()
        
        # Enforce S4 write gating check!
        try:
            verify_remediation_gate(ctx)
        except GateViolationError as gate_err:
            log_step("RemediationAgent", f"Gating check failed: {gate_err}", "ERROR")
            return SubAgentResult(
                agent_name="RemediationAgent",
                success=False,
                error_message=str(gate_err),
                execution_time_ms=(time.time() - start_time) * 1000
            )

        try:
            rows_affected = 0
            log_step("RemediationAgent", f"Executing database mutation: type={action_type}, table={table_name}, column={column_name}", "INFO")
            
            if action_type == "impute_nulls":
                query = f"UPDATE {table_name} SET {column_name} = %s WHERE {column_name} IS NULL"
                cursor.execute(query, (target_val,))
                rows_affected = cursor.rowcount
                db.commit()
                ctx.remediations_applied += rows_affected
                ctx.log_event("REMEDIATOR", f"Imputed {rows_affected} nulls in {table_name}.{column_name} with '{target_val}'.")
                log_step("RemediationAgent", f"Successfully imputed {rows_affected} records in {table_name}.{column_name}.", "SUCCESS")

            elif action_type == "quarantine_anomalies":
                if table_name == "customers" and column_name == "age":
                    query = "UPDATE customers SET is_quarantined = 1 WHERE age IS NOT NULL AND (age < 18 OR age > 120)"
                elif table_name == "customers" and column_name == "email":
                    email_pat = "%@%.%"
                    query = "UPDATE customers SET is_quarantined = 1 WHERE email IS NOT NULL AND email NOT LIKE %s"
                    cursor.execute(query, (email_pat,))
                    rows_affected = cursor.rowcount
                    db.commit()
                    ctx.remediations_applied += rows_affected
                    ctx.log_event("REMEDIATOR", f"Quarantined {rows_affected} invalid rows in table customers based on email violations.")
                    log_step("RemediationAgent", f"Successfully quarantined {rows_affected} rows in customers.email.", "SUCCESS")
                    return SubAgentResult("RemediationAgent", True, data={"rows_affected": rows_affected}, execution_time_ms=(time.time() - start_time) * 1000)
                elif table_name == "transactions" and column_name == "amount":
                    query = "UPDATE transactions SET is_quarantined = 1 WHERE amount IS NOT NULL AND amount <= 0 AND status != 'REFUNDED'"
                elif table_name == "transactions" and column_name == "customer_id":
                    query = "UPDATE transactions SET is_quarantined = 1 WHERE customer_id NOT IN (SELECT id FROM customers)"
                else:
                    log_step("RemediationAgent", f"Unsupported quarantine target: {table_name}.{column_name}", "ERROR")
                    return SubAgentResult("RemediationAgent", False, error_message=f"Unsupported quarantine target: {table_name}.{column_name}")

                cursor.execute(query)
                rows_affected = cursor.rowcount
                db.commit()
                ctx.remediations_applied += rows_affected
                ctx.log_event("REMEDIATOR", f"Quarantined {rows_affected} invalid rows in table {table_name} based on column '{column_name}' violations.")
                log_step("RemediationAgent", f"Successfully quarantined {rows_affected} rows in {table_name}.{column_name}.", "SUCCESS")
                
            execution_time = (time.time() - start_time) * 1000
            return SubAgentResult(
                agent_name="RemediationAgent",
                success=True,
                data={"rows_affected": rows_affected},
                execution_time_ms=execution_time
            )
        except Exception as e:
            db.rollback()
            log_step("RemediationAgent", f"Failed database mutation: {e}", "ERROR")
            return SubAgentResult(
                agent_name="RemediationAgent",
                success=False,
                error_message=str(e),
                execution_time_ms=(time.time() - start_time) * 1000
            )


# ================================================================================
# S7: SESSION STATE AND PERSISTENCE
# ================================================================================
class SessionManager:
    """
    S7 Session Serialization and Handovers.
    Saves and loads states, and forks histories using `list(messages)`.
    """
    @staticmethod
    def save_session(filepath: str, ctx: OrchestrationContext, messages: List[Dict[str, Any]]):
        log_step("SessionManager", f"Serializing session context to {filepath}...", "INFO")
        state = {
            "context": ctx.to_dict(),
            "messages": messages,
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")
        }
        os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
        with open(filepath, "w") as f:
            json.dump(state, f, indent=4)
        ctx.log_event("SESSION_MGR", f"Session saved checkpoint to {os.path.basename(filepath)}.")
        log_step("SessionManager", "Session state successfully written.", "SUCCESS")

    @staticmethod
    def load_session(filepath: str) -> Tuple[OrchestrationContext, List[Dict[str, Any]]]:
        log_step("SessionManager", f"Loading session state from {filepath}...", "INFO")
        with open(filepath, "r") as f:
            state = json.load(f)
        ctx = OrchestrationContext.from_dict(state["context"])
        messages = state["messages"]
        ctx.log_event("SESSION_MGR", f"Session loaded checkpoint from {os.path.basename(filepath)}.")
        log_step("SessionManager", f"Session loaded. Context Session ID: {ctx.session_id}", "SUCCESS")
        return ctx, messages

    @staticmethod
    def fork_session(parent_ctx: OrchestrationContext, messages: List[Dict[str, Any]]) -> Tuple[OrchestrationContext, List[Dict[str, Any]]]:
        """Clones message logs and context to prevent references bleeding into parallel branches."""
        log_step("SessionManager", f"Forking session {parent_ctx.session_id}...", "INFO")
        child_ctx = copy.deepcopy(parent_ctx)
        child_ctx.session_id = f"FORK-{uuid.uuid4().hex[:6].upper()}"
        child_ctx.action_log = []
        child_ctx.log_event("SESSION_MGR", f"Session forked from parent {parent_ctx.session_id}.")
        
        # S7 Safe duplicate of message logs using list conversion
        child_messages = list(messages)
        log_step("SessionManager", f"Session fork complete. New Session ID: {child_ctx.session_id}", "SUCCESS")
        return child_ctx, child_messages


# ================================================================================
# S1: COORDINATOR AGENTIC LOOP (CORE LOGIC)
# ================================================================================
class SupabaseQualityOrchestrator:
    """
    The orchestrator coordinating data quality audits via S1 loop execution.
    Requires an active database connection and the Anthropic API key to run.
    """
    def __init__(self, db_conn: DBConnection):
        self.db = db_conn
        self.client = None
        self.messages = []
        
        log_step("COORDINATOR", "Initializing main coordinator agent...", "INFO")
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            log_step("COORDINATOR", "Missing ANTHROPIC_API_KEY environment variable.", "ERROR")
            raise ValueError("[COORDINATOR] Error: ANTHROPIC_API_KEY is not set. An active API key is required to run the agent loop.")
        if not ANTHROPIC_AVAILABLE:
            log_step("COORDINATOR", "Anthropic library is not installed.", "ERROR")
            raise ImportError("[COORDINATOR] Error: 'anthropic' package is not installed. Please run 'pip install anthropic'.")
        
        self.client = anthropic.Anthropic(api_key=api_key)
        
        # Resolve the best available Anthropic model
        env_model = os.environ.get("ANTHROPIC_MODEL")
        if env_model:
            self.model_name = env_model
            log_step("COORDINATOR", f"Using model from ANTHROPIC_MODEL env var: {self.model_name}", "INFO")
        else:
            try:
                models = self.client.models.list()
                model_ids = [m.id for m in models.data]
                if "claude-3-5-sonnet-20241022" in model_ids:
                    self.model_name = "claude-3-5-sonnet-20241022"
                elif "claude-3-5-sonnet-20240620" in model_ids:
                    self.model_name = "claude-3-5-sonnet-20240620"
                elif "claude-3-5-haiku-20241022" in model_ids:
                    self.model_name = "claude-3-5-haiku-20241022"
                elif "claude-3-haiku-20240307" in model_ids:
                    self.model_name = "claude-3-haiku-20240307"
                else:
                    self.model_name = model_ids[0] if model_ids else "claude-3-5-sonnet-20240620"
                log_step("COORDINATOR", f"Resolved available Anthropic model: {self.model_name}", "SUCCESS")
            except Exception:
                self.model_name = "claude-3-5-sonnet-20240620"
                log_step("COORDINATOR", f"Could not list models. Defaulting to: {self.model_name}", "WARN")
                
        log_step("COORDINATOR", f"Main coordinator agent initialized with Anthropic runtime. Model: {self.model_name}", "SUCCESS")

    def generate_remediation_suggestions(self, table_name: str, profile: Dict[str, Any], report: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Invokes Claude to analyze profiling statistics and data quality violations,
        and generate target remediation suggestions (without writing to the database).
        """
        log_step("COORDINATOR", f"Generating remediation suggestions for table '{table_name}'...", "INFO")
        
        prompt = f"""You are a database quality remediation architect. Analyze the profiling and audit report for the table '{table_name}':

Table Profile: {json.dumps(make_json_serializable(profile))}
Audit Report: {json.dumps(make_json_serializable(report))}

Suggest remediation actions to clean/repair these violations. Focus on:
1. `impute_nulls` for columns with null violations (specify a safe default value, e.g. 'Unknown', 0, '1970-01-01').
2. `quarantine_anomalies` for columns with format regex or boundary violations.

Generate a JSON array of suggestions. Each suggestion must contain:
1. "action_type": Must be exactly one of: "impute_nulls", "quarantine_anomalies".
2. "column_name": Name of the column.
3. "target_val": A valid target value for imputation (or null if action is quarantine).
4. "reasoning": Brief explanation of the suggestion.

Output ONLY a raw JSON array of suggestions. No markdown wrappers or backticks.
Example:
[
  {{"action_type": "impute_nulls", "column_name": "email", "target_val": "unknown@example.com", "reasoning": "Null emails should have placeholder to prevent join dropouts."}},
  {{"action_type": "quarantine_anomalies", "column_name": "age", "target_val": null, "reasoning": "Ages below 18 or above 120 are anomalous and should be quarantined."}}
]
"""
        try:
            response = self.client.messages.create(
                model=self.model_name,
                max_tokens=1500,
                system="You are an expert database repair planner. Output strict JSON only. Do not include markdown formatting or backticks around the JSON.",
                messages=[{"role": "user", "content": prompt}]
            )
            text_blocks = [block.text for block in response.content if hasattr(block, "text") and block.type == "text"]
            content = "".join(text_blocks).strip()
            
            # Extract JSON array
            import re
            start = content.find('[')
            end = content.rfind(']')
            if start != -1 and end != -1 and end > start:
                content_cleaned = content[start:end+1]
            else:
                content_cleaned = content
            
            # Simple cleanup for common escaped chars
            content_cleaned = re.sub(r'\\([a-zA-Z])', r'\\\\\1', content_cleaned)
            content_cleaned = content_cleaned.replace('\n', ' ').replace('\r', '')
            
            return json.loads(content_cleaned)
        except Exception as e:
            log_step("COORDINATOR", f"Failed generating remediation suggestions: {e}", "WARN")
            return []

    def answer_human_question_for_phase(self, table_name: str, phase: str, phase_data: Any, question: str) -> str:
        """
        Uses Claude to answer user questions about the current phase (schema, profile, rules, audit, remediation).
        """
        prompt = f"""You are an advanced database quality engineer co-piloting with a human operator.
We are currently analyzing table: '{table_name}'.
Current Pipeline Phase: '{phase}'

Here is the data context for this phase:
{json.dumps(make_json_serializable(phase_data), indent=2)}

The human operator asks: "{question}"

Provide a clear, technical, helpful, and concise answer to their question using the context above.
"""
        try:
            response = self.client.messages.create(
                model=self.model_name,
                max_tokens=1000,
                system="You are a senior database administrator. Be direct, clear, and professional. Explain technical decisions precisely.",
                messages=[{"role": "user", "content": prompt}]
            )
            text_blocks = [block.text for block in response.content if hasattr(block, "text") and block.type == "text"]
            return "".join(text_blocks).strip()
        except Exception as e:
            return f"Error querying AI Assistant: {e}"

    def run_human_interaction_for_phase(self, table_name: str, phase: str, phase_data: Any, ctx: OrchestrationContext):
        print("\n" + "="*80)
        print(f"💬 HUMAN-IN-THE-LOOP CHANNEL: TABLE '{table_name}' | PHASE: {phase.upper()}")
        print("="*80)
        
        if phase == "schema":
            print(f"Schema discovery completed for '{table_name}'. Columns audited:")
            for col, info in phase_data.items():
                print(f"  • {col}: Type={info['type']}, Nullable={info['nullable']}")
        elif phase == "profile":
            print(f"Profiling statistics completed for '{table_name}'. Metrics calculated:")
            print(json.dumps(make_json_serializable(phase_data), indent=2))
        elif phase == "rules":
            print(f"AI-generated data quality rules for '{table_name}':")
            for idx, r in enumerate(phase_data, 1):
                param_str = f" (Param: {r.get('parameter')})" if r.get('parameter') is not None else ""
                print(f"  {idx}. {r['column']} -> {r['rule_type']}{param_str} | Desc: {r['description']}")
        elif phase == "audit":
            print(f"Audit checks completed for '{table_name}':")
            print(f"  Status: {'🟢 CLEAN (No violations)' if phase_data['is_clean'] else '🔴 VIOLATIONS DETECTED'}")
            print(f"  Total Rows: {phase_data['row_count']}")
            print(f"  Null Violations: {phase_data['null_violations']}")
            print(f"  Range Violations: {phase_data['range_violations']}")
            print(f"  Format Violations: {phase_data['format_violations']}")
            print(f"  Duplicates: {phase_data['duplicate_count']}")
        elif phase == "remediation":
            print(f"Remediation Plan suggestions for '{table_name}':")
            if phase_data:
                for idx, sugg in enumerate(phase_data, 1):
                    action = sugg.get('action_type')
                    col = sugg.get('column_name')
                    val = sugg.get('target_val')
                    reason = sugg.get('reasoning')
                    val_str = f" with '{val}'" if val is not None else ""
                    print(f"  {idx}. [{action}] on '{table_name}.{col}'{val_str}")
                    print(f"     Reason: {reason}")
            else:
                print("  No anomalies found. No remediation needed.")
                
        print("\nCommands:")
        print("  - Type any question to ask the AI assistant about the data shown above.")
        if phase == "remediation" and phase_data:
            print("  - Type 'approve' to execute the proposed remediation actions.")
        print("  - Type 'continue' (or 'c') to proceed to the next pipeline phase.")
        print("="*80)
        
        while True:
            user_input = input(f"\n[{table_name} - {phase}] Option: ").strip()
            if not user_input:
                continue
                
            if user_input.lower() in ['continue', 'c']:
                print(f"Proceeding to the next phase...")
                break
                
            elif user_input.lower() == 'approve' and phase == "remediation":
                if not phase_data:
                    print("No suggestions to execute.")
                    break
                    
                # S4 Gate check!
                if not ctx.manager_approval_granted:
                    print("\n⚠️  [GATE BLOCK] Manager approval is NOT granted for this session (S4).")
                    grant = input("Would you like to grant Manager Approval now to allow writes? (yes/no): ").strip().lower()
                    if grant in ['yes', 'y']:
                        ctx.manager_approval_granted = True
                        log_step("MAIN", "Manager approval granted interactively by human.", "SUCCESS")
                    else:
                        print("Execution skipped. Proceeding without mutations.")
                        break
                
                # Execute each suggestion!
                log_step("COORDINATOR", f"Executing {len(phase_data)} approved remediations...", "INFO")
                for sugg in phase_data:
                    action = sugg.get('action_type')
                    col = sugg.get('column_name')
                    val = sugg.get('target_val')
                    res = RemediationSubAgent.run(self.db, ctx, action, table_name, col, val)
                    if res.success:
                        log_step("COORDINATOR", f"Successfully applied: {action} on {table_name}.{col}", "SUCCESS")
                    else:
                        log_step("COORDINATOR", f"Failed applying {action} on {table_name}.{col}: {res.error_message}", "ERROR")
                break
                
            else:
                # User asked a question! Ask Claude to answer it.
                print(f"\n[AI Assistant is thinking...]")
                answer = self.answer_human_question_for_phase(table_name, phase, phase_data, user_input)
                print(f"\n🤖 AI Response:")
                print(answer)
                print("\n" + "-"*50)

    def process_pipeline(self, ctx: OrchestrationContext) -> OrchestrationContext:
        """
        S1 & S6 Loop: Executes task decomposition.
        Uses a Fixed Path segment for discovery/audits, then an Adaptive Path for remediations.
        """
        # Create output directory for metadata results
        output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "outputs")
        os.makedirs(output_dir, exist_ok=True)

        ctx.log_event("COORDINATOR", f"Starting audit pipeline {ctx.session_id}.")
        log_step("COORDINATOR", "==================================================", "INFO")
        log_step("COORDINATOR", f"Starting Quality Pipeline. Session ID: {ctx.session_id}", "INFO")
        log_step("COORDINATOR", "==================================================", "INFO")
        
        # ----------------------------------------------------------------
        # S6 Fixed Path Segment: Table Discovery & Schema Audits
        # ----------------------------------------------------------------
        ctx.log_event("S6_DECOMPOSITION", "Entering Fixed Path: Catalog discovery...")
        log_step("S6_DECOMPOSITION", "[1. FIXED PATH] Executing Table Discovery...", "INFO")
        
        # 1. Discover Tables
        res = ListTablesSubAgent.run(self.db)
        if not res.success:
            ctx.last_error = f"Table discovery failed: {res.error_message}"
            ctx.log_event("COORDINATOR", f"Pipeline aborted. {res.error_message}")
            log_step("COORDINATOR", f"Pipeline execution aborted: {res.error_message}", "ERROR")
            return ctx
            
        ctx.target_tables = res.data["tables"]
        ctx.log_event("COORDINATOR", f"Discovered target catalog tables: {ctx.target_tables}")
        
        # 2. Schema Audits
        log_step("S6_DECOMPOSITION", "[2. FIXED PATH] Executing Schema Audits...", "INFO")
        for table in ctx.target_tables:
            schema_res = SchemaAuditSubAgent.run(self.db, table)
            if schema_res.success:
                ctx.schemas_audited[table] = schema_res.data["columns"]
                ctx.log_event("COORDINATOR", f"Audited schema for {table}: {list(schema_res.data['columns'].keys())}")
                self.run_human_interaction_for_phase(table, "schema", schema_res.data["columns"], ctx)
            else:
                ctx.last_error = f"Schema audit failed on table {table}: {schema_res.error_message}"
                log_step("COORDINATOR", f"Pipeline execution aborted: {schema_res.error_message}", "ERROR")
                return ctx
                
        ctx.schema_verified = True
        
        # 3. Data Profiling & Agentic Rule Generation & Execution
        log_step("S6_DECOMPOSITION", "[3. FIXED PATH] Executing Metadata-Driven Profiling and Rule Generation...", "INFO")
        for table in ctx.target_tables:
            # Step 3.1: Profile table data distribution
            profile_res = TableProfilerSubAgent.run(self.db, table)
            if not profile_res.success:
                ctx.last_error = f"Profiling failed on table {table}: {profile_res.error_message}"
                log_step("COORDINATOR", f"Pipeline execution aborted: {profile_res.error_message}", "ERROR")
                return ctx
            
            profile_data = profile_res.data
            
            # Save profile output
            profile_filepath = os.path.join(output_dir, f"profile_{table}.json")
            try:
                with open(profile_filepath, "w", encoding="utf-8") as f:
                    json.dump(make_json_serializable(profile_data), f, indent=2)
                log_step("COORDINATOR", f"Saved table profile to {profile_filepath}", "SUCCESS")
            except Exception as e:
                log_step("COORDINATOR", f"Failed to save profile JSON: {e}", "WARN")
                
            self.run_human_interaction_for_phase(table, "profile", profile_data, ctx)
            
            # Step 3.2: Let Claude analyze profile and dynamically generate validation rules (with self-healing retry loop)
            retry_count = 0
            max_retries = 3
            last_error_context = ""
            generated_rules = []
            exec_res = None
            
            while retry_count <= max_retries:
                if retry_count > 0:
                    log_step("RuleGeneratorAgent", f"Self-correction retry {retry_count} of {max_retries} for table '{table}'...", "WARN")
                    rules_res = RuleGeneratorAgent.run(self.client, self.model_name, profile_data, error_context=last_error_context)
                else:
                    rules_res = RuleGeneratorAgent.run(self.client, self.model_name, profile_data)
                
                if not rules_res.success:
                    last_error_context = f"Rule JSON generation/parsing failed: {rules_res.error_message}"
                    retry_count += 1
                    continue
                
                generated_rules = rules_res.data["rules"]
                
                # Step 3.3: Execute compiled SQL checks to test rules validity
                exec_res = DynamicExecutorSubAgent.run(self.db, table, profile_data["row_count"], generated_rules)
                if exec_res.success:
                    # SQL compiled and executed successfully! Proceed
                    break
                else:
                    last_error_context = f"SQL Compilation/Execution error on PostgreSQL: {exec_res.error_message}. The rules you generated caused a database syntax error or column reference error. Please check column names, value types, and format regex expressions, and produce corrected rules."
                    retry_count += 1
            
            if retry_count > max_retries or exec_res is None or not exec_res.success:
                ctx.last_error = f"Rule generation & validation failed on table {table} after {max_retries} self-correction retries. Last error: {last_error_context}"
                log_step("COORDINATOR", f"Pipeline execution aborted: {ctx.last_error}", "ERROR")
                return ctx
                
            # Save generated rules output
            rules_filepath = os.path.join(output_dir, f"rules_{table}.json")
            try:
                with open(rules_filepath, "w", encoding="utf-8") as f:
                    json.dump(generated_rules, f, indent=2)
                log_step("COORDINATOR", f"Saved generated rules to {rules_filepath}", "SUCCESS")
            except Exception as e:
                log_step("COORDINATOR", f"Failed to save rules JSON: {e}", "WARN")
                
            self.run_human_interaction_for_phase(table, "rules", generated_rules, ctx)
                
            ctx.table_reports[table] = exec_res.data["report"]
            ctx.log_event("COORDINATOR", f"Completed DQ dynamic audit on {table}. Clean: {exec_res.data['report']['is_clean']}")
            
            # Save execution report output
            report_filepath = os.path.join(output_dir, f"report_{table}.json")
            try:
                with open(report_filepath, "w", encoding="utf-8") as f:
                    json.dump(exec_res.data["report"], f, indent=2)
                log_step("COORDINATOR", f"Saved audit report to {report_filepath}", "SUCCESS")
            except Exception as e:
                log_step("COORDINATOR", f"Failed to save report JSON: {e}", "WARN")
                
            self.run_human_interaction_for_phase(table, "audit", exec_res.data["report"], ctx)
                
            # Step 3.4: Generate Remediation Suggestions Report
            suggestions = []
            if not exec_res.data["report"]["is_clean"]:
                suggestions = self.generate_remediation_suggestions(table, profile_data, exec_res.data["report"])
            
            # Save suggestions output
            suggestions_filepath = os.path.join(output_dir, f"remediation_suggestions_{table}.json")
            try:
                with open(suggestions_filepath, "w", encoding="utf-8") as f:
                    json.dump(suggestions, f, indent=2)
                log_step("COORDINATOR", f"Saved remediation suggestions to {suggestions_filepath}", "SUCCESS")
            except Exception as e:
                log_step("COORDINATOR", f"Failed to save suggestions JSON: {e}", "WARN")
                
            # Step 3.5: Run Human-in-the-Loop Interaction for remediation phase
            self.run_human_interaction_for_phase(table, "remediation", suggestions, ctx)
            
        ctx.profiling_completed = True
        ctx.anomaly_scan_completed = True

        # Check if there are any violations
        has_anomalies = any(not r["is_clean"] for r in ctx.table_reports.values())
        if not has_anomalies:
            ctx.log_event("COORDINATOR", "Catalog is clean. Fixed path concluded. No mutations needed.")
            log_step("COORDINATOR", "Database catalog tables passed all audits cleanly. No remediation required.", "SUCCESS")
            return ctx
            
        # ----------------------------------------------------------------
        # S6 Adaptive Path Segment: Remediation Router via S1 Loop
        # ----------------------------------------------------------------
        ctx.log_event("S6_DECOMPOSITION", "Entering Adaptive Path: Remediation loop started.")
        log_step("S6_DECOMPOSITION", "[4. ADAPTIVE PATH] Initializing Remediation Router Loop...", "INFO")
        
        self._run_live_agentic_loop(ctx)
            
        return ctx

    def _run_live_agentic_loop(self, ctx: OrchestrationContext):
        """Runs the real multi-turn S1 Agentic Loop using Claude Tool Calls."""
        ctx.log_event("S1_LOOP", "Spawning live agent loop with Claude...")
        log_step("S1_LOOP", "Spawning live coordinator agentic loop...", "INFO")
        
        # Define tools available to Claude
        tools = [
            {
                "name": "repair_nulls",
                "description": "Impute null fields in a database table with a safe default value.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "table_name": {"type": "string"},
                        "column_name": {"type": "string"},
                        "default_value": {"type": "string"}
                    },
                    "required": ["table_name", "column_name", "default_value"]
                }
            },
            {
                "name": "quarantine_records",
                "description": "Quarantine invalid records matching specific anomaly criteria in a table.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "table_name": {"type": "string"},
                        "column_name": {"type": "string"}
                    },
                    "required": ["table_name", "column_name"]
                }
            }
        ]

        # Initialize conversation messages if empty
        if not self.messages:
            self.messages = [
                {
                    "role": "user",
                    "content": f"The database has anomalies. Review the following report and run repairs. "
                               f"Report: {json.dumps(ctx.table_reports)}\n"
                               f"Safety context: Schema verified = {ctx.schema_verified}, "
                               f"Manager approval granted = {ctx.manager_approval_granted}."
                }
            ]

        while ctx.current_turn < ctx.max_turns:
            ctx.current_turn += 1
            log_step("S1_LOOP", f"--------------------------------------------------", "INFO")
            log_step("S1_LOOP", f"Turn {ctx.current_turn} of {ctx.max_turns}: Sending context to Claude...", "INFO")
            log_step("S1_LOOP", f"--------------------------------------------------", "INFO")
            ctx.log_event("S1_LOOP", f"Dispatching Turn {ctx.current_turn} to Claude...")
            
            try:
                response = self.client.messages.create(
                    model=self.model_name,
                    max_tokens=800,
                    system="You are a senior database reconciliation assistant. Your job is to call the correct repair tool "
                           "to resolve quality violations in the database. Complete repairs one by one. Once all repairs are finished, "
                           "or if you encounter an error/block, explain the situation and finish.",
                    messages=self.messages,
                    tools=tools
                )
                
                # Check for direct text reply (terminal condition)
                tool_calls = [c for c in response.content if c.type == "tool_use"]
                
                if not tool_calls:
                    log_step("S1_LOOP", "Agent returned direct conversational text response. Concluding loop.", "SUCCESS")
                    agent_text = "".join([b.text for b in response.content if hasattr(b, "text") and b.type == "text"])
                    log_step("AGENT", f"Agent Output: {agent_text}", "SUCCESS")
                    ctx.log_event("S1_LOOP", "Agent loop concluded (Stop Reason: Direct Text Response).")
                    ctx.reconciliation_completed = True
                    break

                # Execute requested tools
                tool_results_content = []
                for tool in tool_calls:
                    t_name = tool.name
                    t_id = tool.id
                    args = tool.input
                    
                    log_step("S1_LOOP", f"Agent requested tool invocation: name='{t_name}', args={args}", "INFO")
                    ctx.log_event("S1_LOOP", f"Agent called tool: '{t_name}' with parameters {json.dumps(args)}")
                    
                    # Tool dispatch
                    if t_name == "repair_nulls":
                        res = RemediationSubAgent.run(
                            self.db, ctx, "impute_nulls", 
                            args["table_name"], args["column_name"], args["default_value"]
                        )
                    elif t_name == "quarantine_records":
                        res = RemediationSubAgent.run(
                            self.db, ctx, "quarantine_anomalies",
                            args["table_name"], args["column_name"]
                        )
                    else:
                        res = SubAgentResult("RemediationAgent", False, error_message=f"Unknown tool name: {t_name}")
                    
                    # Convert outcome to tool result envelope
                    if res.success:
                        out_envelope = {"isError": False, "rows_affected": res.data.get("rows_affected", 0)}
                        log_step("S1_LOOP", f"Tool executed successfully: {out_envelope}", "SUCCESS")
                    else:
                        out_envelope = {
                            "isError": True, 
                            "isRetryable": False,
                            "error": res.error_message
                        }
                        log_step("S1_LOOP", f"Tool execution failed: {out_envelope}", "ERROR")
                    
                    ctx.log_event("S1_LOOP", f"Tool outcome envelope: {json.dumps(out_envelope)}")
                    tool_results_content.append({
                        "type": "tool_result",
                        "tool_use_id": t_id,
                        "content": json.dumps(out_envelope),
                        "is_error": out_envelope["isError"]
                    })
                    
                    # Stop pipeline if a hard error was encountered
                    if out_envelope["isError"]:
                        ctx.last_error = out_envelope["error"]
                        ctx.log_event("COORDINATOR", f"Encountered gate block or database error: {out_envelope['error']}. Halted.")
                        log_step("COORDINATOR", f"Encountered error/gate violation: {out_envelope['error']}. Pipeline halted.", "ERROR")
                        break

                # Add assistant response to messages
                self.messages.append({"role": "assistant", "content": response.content})
                # Add tool results to messages
                self.messages.append({"role": "user", "content": tool_results_content})

                # If an error halted us, break out of loop
                if ctx.last_error:
                    break

            except Exception as e:
                ctx.last_error = f"Agent loop API failure: {str(e)}"
                log_step("S1_LOOP", f"Exception during turn execution: {e}", "ERROR")
                ctx.log_event("S1_LOOP", f"Exception during turn: {e}")
                break


# ================================================================================
# PIPELINE DEMO ENTRYPOINT
# ================================================================================
def main():
    print("=" * 80)
    print("🚀 ADVANCED MULTI-AGENT SUPABASE QUALITY ORCHESTRATION PIPELINE")
    print("=" * 80)

    # 1. Read environment variables
    db_uri = os.environ.get("SUPABASE_DB_URL")
    api_key = os.environ.get("ANTHROPIC_API_KEY")

    if not db_uri:
        log_step("MAIN", "SUPABASE_DB_URL not found. Connection cannot be established.", "ERROR")
        print("\n[CONFIG ERROR] Please configure SUPABASE_DB_URL in your .env file or system environment.")
        print("Example: SUPABASE_DB_URL=postgresql://postgres:[password]@db.[project-id].supabase.co:5432/postgres")
        sys.exit(1)

    if not api_key:
        log_step("MAIN", "ANTHROPIC_API_KEY not found. Agent loop cannot run.", "ERROR")
        print("\n[CONFIG ERROR] Please configure ANTHROPIC_API_KEY in your .env file or system environment.")
        sys.exit(1)

    # 2. Establish DB connection
    try:
        db = DBConnection(connection_string=db_uri)
    except Exception as e:
        log_step("MAIN", f"Database initialization failed: {e}", "ERROR")
        sys.exit(1)

    # 3. Instantiate Orchestration Context (S3)
    ctx = OrchestrationContext(
        session_id=f"DQ-SESSION-{uuid.uuid4().hex[:6].upper()}",
        manager_approval_granted=False # Starts FALSE to test S4 Safety Gating!
    )

    # 4. Create Orchestrator (S1 Engine)
    try:
        orchestrator = SupabaseQualityOrchestrator(db_conn=db)
    except Exception as e:
        log_step("MAIN", f"Orchestrator initialization failed: {e}", "ERROR")
        sys.exit(1)
    
    # 5. Execute pipeline
    log_step("MAIN", "Executing Interactive Pipeline Run...", "INFO")
    final_ctx = orchestrator.process_pipeline(ctx)
    
    print("\n" + "=" * 80)
    print("📋 FINAL PIPELINE RUN SUMMARY")
    print("=" * 80)
    print(f"Session ID       : {final_ctx.session_id}")
    print(f"Tables Found     : {final_ctx.target_tables}")
    print(f"Schema Verified  : {final_ctx.schema_verified}")
    print(f"Anomaly Scan Run : {final_ctx.anomaly_scan_completed}")
    print(f"Manager Approved : {final_ctx.manager_approval_granted}")
    print(f"Repairs Complete : {final_ctx.reconciliation_completed}")
    print(f"Remediations Done: {final_ctx.remediations_applied} records modified")
    print(f"Last Pipeline Err: {final_ctx.last_error}")
    print("=" * 80 + "\n")

    # Save final session context (S7)
    session_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scratch", f"session_{final_ctx.session_id}.json")
    SessionManager.save_session(session_file, final_ctx, orchestrator.messages)
    
    # Save overall summary report (S7)
    overall_summary = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "session_id": final_ctx.session_id,
        "manager_approval_granted": final_ctx.manager_approval_granted,
        "tables_processed": final_ctx.target_tables,
        "remediations_applied": final_ctx.remediations_applied,
        "schema_verified": final_ctx.schema_verified,
        "table_reports": final_ctx.table_reports,
        "status": "SUCCESS" if not final_ctx.last_error else "FAILURE",
        "last_error": final_ctx.last_error
    }
    
    summary_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "outputs", "overall_summary.json")
    try:
        with open(summary_file, "w", encoding="utf-8") as f:
            json.dump(overall_summary, f, indent=2)
        log_step("MAIN", f"Saved final overall quality summary report to {summary_file}", "SUCCESS")
    except Exception as e:
        log_step("MAIN", f"Failed to save overall summary JSON: {e}", "WARN")
    
    # Close connection
    db.conn.close()
    log_step("MAIN", "Pipeline execution finalized.", "SUCCESS")


if __name__ == "__main__":
    main()
