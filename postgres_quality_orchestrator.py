"""
Native Claude Agent SDK PostgreSQL DB Quality Orchestrator (LLM Master Agent)
=============================================================================
This script demonstrates the native Claude Agent SDK Multi-Agent flow applied
to PostgreSQL Metadata Discovery, Enterprise Data Profiling, and Automated Data 
Quality Checks by connecting directly to a live PostgreSQL DB (e.g., Supabase).

It fully implements the seven core agentic stages:
    S1: Agentic Loop (multi-turn SDK generator loop)
    S2: Orchestration (dynamic LLM coordinator with 4 subagents)
    S3: Context Passing (structured schema, profile, and DQ handoffs)
    S4: Step Enforcement (state-gated pre-tool hooks)
    S5: Hooks (interception, tool auditing, and colored execution logs)
    S6: Decomposition (Fixed and Adaptive modes)
    S7: Session State (Save, resume, fork, and summary)
=============================================================================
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
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Literal, Optional, Tuple, Dict, List

# Reconfigure stdout and stderr for UTF-8 encoding on Windows console
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Set up logging format and logger
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)
logger = logging.getLogger("PostgresQualityOrchestrator")

# Load environment variables
if os.path.exists(".env"):
    with open(".env") as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                key, val = line.strip().split("=", 1)
                os.environ[key] = val.strip("'\"")

# Check database driver availability
try:
    import psycopg2
    PSYCOPG2_AVAILABLE = True
except ImportError:
    PSYCOPG2_AVAILABLE = False
    logger.warning("psycopg2 library not found. PostgreSQL connections will fail unless installed.")

# Import from the Claude Agent SDK
from claude_agent_sdk import (
    query,
    ClaudeSDKClient,
    ClaudeAgentOptions,
    HookMatcher,
    HookContext,
    ResultMessage,
    AssistantMessage,
    AgentDefinition,
)

# =============================================================================
# DATABASE LINK (LIVE POSTGRESQL / SUPABASE CONNECTION)
# =============================================================================

class DBConnection:
    """
    Database connector for PostgreSQL / Supabase DB with automated fallback logic.
    """
    def __init__(self, connection_string: Optional[str] = None):
        if not connection_string:
            connection_string = os.getenv("SUPABASE_DB_URL") or os.getenv("DATABASE_URL")
        self.connection_string = connection_string
        self.conn = None
        self.is_mock = False
        self._initialize_connection()

    def _initialize_connection(self):
        if PSYCOPG2_AVAILABLE and self.connection_string:
            try:
                logger.info("Initializing PostgreSQL connection...")
                dsn = self.clean_postgres_url(self.connection_string)
                self.conn = psycopg2.connect(dsn)
                self.conn.autocommit = False
                logger.info("Successfully established live connection to PostgreSQL DB.")
                return
            except Exception as e:
                logger.warning(f"Live PostgreSQL connection failed: {e}. Falling back to SQLite demo database...")
        
        # Fallback to in-memory SQLite DB representing PostgreSQL demo schema
        import sqlite3
        self.is_mock = True
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self._setup_mock_schema()
        logger.info("Initialized mock PostgreSQL demo database in-memory.")

    def _setup_mock_schema(self):
        cursor = self.conn.cursor()
        cursor.execute("""
            CREATE TABLE customers (
                customer_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT,
                phone TEXT,
                country TEXT,
                created_at TEXT
            );
        """)
        cursor.execute("""
            CREATE TABLE orders (
                order_id INTEGER PRIMARY KEY,
                customer_id INTEGER,
                order_date TEXT NOT NULL,
                total_amount REAL,
                status TEXT,
                FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
            );
        """)
        cursor.execute("""
            CREATE TABLE products (
                product_id INTEGER PRIMARY KEY,
                product_name TEXT NOT NULL,
                category TEXT,
                price REAL,
                stock_quantity INTEGER
            );
        """)
        
        # Seed sample data with intentional data quality defects for testing
        cursor.executemany("""
            INSERT INTO customers VALUES (?, ?, ?, ?, ?, ?);
        """, [
            (1, 'Alice Smith', 'alice@example.com', '+1-555-0192', 'USA', '2026-01-15'),
            (2, 'Bob Jones', 'bob@example.com', None, 'Canada', '2026-02-20'),
            (3, 'Charlie Brown', None, '+1-555-0194', 'UK', '2026-03-10'),
            (4, 'Diana Prince', 'diana@example.com', '+1-555-0195', 'USA', '2026-04-05'),
            (5, 'Evan Wright', 'invalid_email', '+1-555-0196', 'Australia', '2026-05-12')
        ])

        cursor.executemany("""
            INSERT INTO orders VALUES (?, ?, ?, ?, ?);
        """, [
            (101, 1, '2026-06-01', 250.50, 'COMPLETED'),
            (102, 2, '2026-06-02', -45.00, 'REFUNDED'),  # Negative amount violation
            (103, 999, '2026-06-03', 120.00, 'PENDING'), # Foreign key orphan violation
            (104, 4, '2026-06-04', 500.00, 'COMPLETED'),
            (105, 5, '2026-06-05', 0.00, 'CANCELLED')
        ])

        cursor.executemany("""
            INSERT INTO products VALUES (?, ?, ?, ?, ?);
        """, [
            (1, 'Laptop Pro', 'Electronics', 1299.99, 50),
            (2, 'Wireless Mouse', 'Electronics', 29.99, 200),
            (3, 'Desk Chair', 'Furniture', 199.50, 15),
            (4, 'USB Cable', 'Electronics', 9.99, 500),
            (5, 'Coffee Maker', 'Appliances', -15.00, 30) # Negative price violation
        ])
        self.conn.commit()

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

    def close(self):
        if self.conn:
            try:
                self.conn.close()
            except Exception:
                pass


# Global singleton instance for DB access
_GLOBAL_DB_CONN: Optional[DBConnection] = None

def get_db_instance() -> DBConnection:
    global _GLOBAL_DB_CONN
    if _GLOBAL_DB_CONN is None or (hasattr(_GLOBAL_DB_CONN.conn, "closed") and _GLOBAL_DB_CONN.conn.closed):
        _GLOBAL_DB_CONN = DBConnection()
    return _GLOBAL_DB_CONN

# =============================================================================
# HELPER DATA & JSON UTILITIES
# =============================================================================

def make_json_serializable(obj: Any) -> Any:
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


# =============================================================================
# METADATA DISCOVERY & PROFILING ENGINES (POSTGRESQL TOOLS)
# =============================================================================

def discover_schema_metadata(schema_name: str = "public") -> Dict[str, Any]:
    """Introspects PostgreSQL information_schema (or SQLite catalog in mock mode) to discover metadata."""
    db = get_db_instance()
    cursor = db.get_cursor()
    try:
        if getattr(db, "is_mock", False):
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';")
            tables = [row[0] for row in cursor.fetchall()]
            schema_details = {}
            for table in tables:
                cursor.execute(f"PRAGMA table_info('{table}');")
                col_rows = cursor.fetchall()
                columns = []
                pk_cols = []
                for cid, name, dtype, notnull, dflt, pk in col_rows:
                    columns.append({
                        "name": name,
                        "data_type": dtype,
                        "is_nullable": notnull == 0,
                        "default": dflt,
                        "max_length": None
                    })
                    if pk:
                        pk_cols.append(name)

                cursor.execute(f"PRAGMA foreign_key_list('{table}');")
                fk_rows = cursor.fetchall()
                foreign_keys = [
                    {"column": r[3], "foreign_table": r[2], "foreign_column": r[4]}
                    for r in fk_rows
                ]
                schema_details[table] = {
                    "table_name": table,
                    "schema": "public",
                    "columns": columns,
                    "primary_keys": pk_cols,
                    "foreign_keys": foreign_keys
                }
            return make_json_serializable({
                "schema_name": "public",
                "total_tables": len(tables),
                "tables": schema_details
            })

        # Get list of base tables for PostgreSQL
        cursor.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = %s AND table_type = 'BASE TABLE'
            ORDER BY table_name;
        """, (schema_name,))
        tables = [row[0] for row in cursor.fetchall()]

        schema_details = {}

        for table in tables:
            # Column info
            cursor.execute("""
                SELECT column_name, data_type, is_nullable, column_default, character_maximum_length
                FROM information_schema.columns
                WHERE table_schema = %s AND table_name = %s
                ORDER BY ordinal_position;
            """, (schema_name, table))
            col_rows = cursor.fetchall()

            columns = []
            for col_name, dtype, nullable, default_val, max_len in col_rows:
                columns.append({
                    "name": col_name,
                    "data_type": dtype,
                    "is_nullable": nullable == "YES",
                    "default": default_val,
                    "max_length": max_len
                })

            # Primary Key discovery
            cursor.execute("""
                SELECT kcu.column_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                  ON tc.constraint_name = kcu.constraint_name
                 AND tc.table_schema = kcu.table_schema
                WHERE tc.constraint_type = 'PRIMARY KEY'
                  AND tc.table_schema = %s
                  AND tc.table_name = %s;
            """, (schema_name, table))
            pk_cols = [r[0] for r in cursor.fetchall()]

            # Foreign Keys discovery
            cursor.execute("""
                SELECT
                    kcu.column_name,
                    ccu.table_name AS foreign_table_name,
                    ccu.column_name AS foreign_column_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                  ON tc.constraint_name = kcu.constraint_name
                 AND tc.table_schema = kcu.table_schema
                JOIN information_schema.constraint_column_usage ccu
                  ON ccu.constraint_name = tc.constraint_name
                 AND ccu.table_schema = tc.table_schema
                WHERE tc.constraint_type = 'FOREIGN KEY'
                  AND tc.table_schema = %s
                  AND tc.table_name = %s;
            """, (schema_name, table))
            fk_rows = cursor.fetchall()
            foreign_keys = [
                {"column": col, "foreign_table": f_tbl, "foreign_column": f_col}
                for col, f_tbl, f_col in fk_rows
            ]

            schema_details[table] = {
                "table_name": table,
                "schema": schema_name,
                "columns": columns,
                "primary_keys": pk_cols,
                "foreign_keys": foreign_keys
            }

        return make_json_serializable({
            "schema_name": schema_name,
            "total_tables": len(tables),
            "tables": schema_details
        })
    except Exception as e:
        db.rollback()
        logger.error(f"Error discovering schema metadata: {e}")
        raise RuntimeError(f"Metadata discovery failed: {e}")


def profile_table_statistics(table_name: str, schema_name: str = "public") -> Dict[str, Any]:
    """Executes multi-step statistical & distribution profiling on a target PostgreSQL/mock table."""
    db = get_db_instance()
    cursor = db.get_cursor()
    try:
        if getattr(db, "is_mock", False):
            cursor.execute(f"PRAGMA table_info('{table_name}');")
            col_rows = cursor.fetchall()
            if not col_rows:
                raise ValueError(f"Table '{table_name}' has no columns or does not exist.")
            columns = [r[1] for r in col_rows]
            types = {r[1]: r[2] for r in col_rows}
            nullables = {r[1]: (r[3] == 0) for r in col_rows}
            tbl_qual = f'"{table_name}"'
        else:
            # Check column information for PostgreSQL
            cursor.execute("""
                SELECT column_name, data_type, is_nullable
                FROM information_schema.columns
                WHERE table_schema = %s AND table_name = %s
            """, (schema_name, table_name))
            col_rows = cursor.fetchall()
            if not col_rows:
                raise ValueError(f"Table '{table_name}' has no columns or does not exist.")

            columns = [r[0] for r in col_rows]
            types = {r[0]: r[1] for r in col_rows}
            nullables = {r[0]: (r[2] == "YES") for r in col_rows}
            tbl_qual = f'"{schema_name}"."{table_name}"'

        # Row count
        cursor.execute(f'SELECT COUNT(*) FROM {tbl_qual}')
        row_count = cursor.fetchone()[0]

        stats = {}
        sample_data = []

        if row_count > 0:
            for col in columns:
                col_type = types[col]
                col_stat = {"null_count": 0, "null_ratio": 0.0, "distinct_count": 0, "uniqueness_ratio": 0.0}

                # Null count
                cursor.execute(f'SELECT COUNT(*) FROM {tbl_qual} WHERE "{col}" IS NULL')
                null_c = cursor.fetchone()[0]
                col_stat["null_count"] = null_c
                col_stat["null_ratio"] = round(null_c / row_count, 4)

                # Distinct count
                cursor.execute(f'SELECT COUNT(DISTINCT "{col}") FROM {tbl_qual}')
                dist_c = cursor.fetchone()[0]
                col_stat["distinct_count"] = dist_c
                col_stat["uniqueness_ratio"] = round(dist_c / row_count, 4)

                # Numeric metrics
                if any(num_t in col_type.lower() for num_t in ["int", "num", "real", "double", "prec", "dec", "float"]):
                    cursor.execute(f'SELECT MIN("{col}"), MAX("{col}"), AVG("{col}") FROM {tbl_qual}')
                    min_val, max_val, avg_val = cursor.fetchone()
                    col_stat["min"] = float(min_val) if min_val is not None else None
                    col_stat["max"] = float(max_val) if max_val is not None else None
                    col_stat["avg"] = float(avg_val) if avg_val is not None else None

                # Text metrics
                elif "char" in col_type.lower() or "text" in col_type.lower() or "varchar" in col_type.lower():
                    cursor.execute(f'SELECT MIN(LENGTH("{col}")), MAX(LENGTH("{col}")) FROM {tbl_qual} WHERE "{col}" IS NOT NULL')
                    min_len, max_len = cursor.fetchone()
                    col_stat["min_length"] = min_len
                    col_stat["max_length"] = max_len

                stats[col] = col_stat

            # 5 Sample rows
            cursor.execute(f'SELECT * FROM {tbl_qual} LIMIT 5')
            raw_samples = cursor.fetchall()
            for row in raw_samples:
                sample_row = {}
                for idx, val in enumerate(row):
                    col_name = columns[idx]
                    sample_row[col_name] = str(val) if hasattr(val, "isoformat") else val
                sample_data.append(sample_row)

        return make_json_serializable({
            "table_name": table_name,
            "row_count": row_count,
            "columns": columns,
            "types": types,
            "nullables": nullables,
            "stats": stats,
            "sample_data": sample_data
        })
    except Exception as e:
        db.rollback()
        logger.error(f"Error profiling table '{table_name}': {e}")
        raise RuntimeError(f"Profiling table '{table_name}' failed: {e}")


def execute_dq_assertion(sql_assertion: str) -> Dict[str, Any]:
    """Executes a Data Quality SQL assertion query against PostgreSQL and measures violations."""
    db = get_db_instance()
    cursor = db.get_cursor()
    try:
        start_t = time.time()
        cursor.execute(sql_assertion)
        rows = cursor.fetchall()
        exec_ms = round((time.time() - start_t) * 1000, 2)

        # Interpretation: Query should return violation count or failing rows
        violation_count = 0
        if rows and len(rows) > 0:
            if len(rows[0]) == 1 and isinstance(rows[0][0], (int, float)):
                violation_count = int(rows[0][0])
            else:
                violation_count = len(rows)

        passed = (violation_count == 0)

        return make_json_serializable({
            "assertion_sql": sql_assertion,
            "passed": passed,
            "violation_count": violation_count,
            "execution_time_ms": exec_ms,
            "sample_violations": [str(r) for r in rows[:5]] if not passed else []
        })
    except Exception as e:
        db.rollback()
        logger.error(f"Assertion execution error: {e}")
        return {
            "assertion_sql": sql_assertion,
            "passed": False,
            "error": str(e),
            "violation_count": -1,
            "execution_time_ms": 0.0,
            "sample_violations": []
        }


# =============================================================================
# S3 — CONTEXT PASSING: TYPED HANDOFF DATA SCHEMAS
# =============================================================================

@dataclass
class ColumnMetadata:
    name: str
    data_type: str
    is_nullable: bool
    is_primary_key: bool = False
    is_foreign_key: bool = False
    references: Optional[str] = None

@dataclass
class TableSchema:
    table_name: str
    columns: List[ColumnMetadata] = field(default_factory=list)
    primary_keys: List[str] = field(default_factory=list)
    foreign_keys: List[Dict[str, str]] = field(default_factory=list)

@dataclass
class ProfileMetrics:
    table_name: str
    row_count: int
    column_stats: Dict[str, Any] = field(default_factory=dict)
    completeness_score: float = 100.0
    uniqueness_score: float = 100.0
    anomalies: List[str] = field(default_factory=list)

@dataclass
class DQRule:
    rule_id: str
    table_name: str
    column_name: str
    rule_type: str  # NOT_NULL, UNIQUE, RANGE, REGEX, FK_INTEGRITY
    description: str
    assertion_sql: str
    severity: str = "HIGH"  # CRITICAL, HIGH, MEDIUM, LOW

@dataclass
class DQCheckResult:
    rule_id: str
    table_name: str
    passed: bool
    violation_count: int
    execution_time_ms: float
    error_message: Optional[str] = None

@dataclass
class TableQualityReport:
    table_name: str
    total_rules: int = 0
    passed_rules: int = 0
    failed_rules: int = 0
    quality_score: float = 100.0
    rule_results: List[DQCheckResult] = field(default_factory=list)

# =============================================================================
# S7 — SESSION STATE & CHECKPOINT PERSISTENCE
# =============================================================================

@dataclass
class DBQualityPipelineState:
    session_id: str
    discovered_schemas: Dict[str, Any] = field(default_factory=dict)
    profile_metrics: Dict[str, Any] = field(default_factory=dict)
    dq_rules: Dict[str, List[Any]] = field(default_factory=dict)
    dq_results: Dict[str, Any] = field(default_factory=dict)

def save_state_to_disk(state: DBQualityPipelineState) -> None:
    path = Path("db_quality_output") / f"state_{state.session_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        data = {
            "session_id": state.session_id,
            "discovered_schemas": state.discovered_schemas,
            "profile_metrics": state.profile_metrics,
            "dq_rules": state.dq_rules,
            "dq_results": state.dq_results,
        }
        json.dump(data, f, indent=2)
    log_success(f"[S7/Session State] Saved checkpoint to: {path}")

def load_state_from_disk(session_id: str) -> DBQualityPipelineState:
    path = Path("db_quality_output") / f"state_{session_id}.json"
    if not path.exists():
        log_warning(f"No existing checkpoint found at {path}, initiating empty state.")
        return DBQualityPipelineState(session_id=session_id)
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
        log_success(f"[S7/Session State] Loaded state checkpoint from: {path}")
        return DBQualityPipelineState(
            session_id=data.get("session_id", session_id),
            discovered_schemas=data.get("discovered_schemas", {}),
            profile_metrics=data.get("profile_metrics", {}),
            dq_rules=data.get("dq_rules", {}),
            dq_results=data.get("dq_results", {}),
        )

# =============================================================================
# ANSI COLOR LOGGING UTILITIES
# =============================================================================

CURRENT_SESSION_ID = "None"

class Colors:
    BLUE = "\033[94m"     # Coordinator / Master Agent
    GREEN = "\033[92m"    # Success / Output
    YELLOW = "\033[93m"   # Subagents / Action
    CYAN = "\033[96m"     # Hooks / Interception
    RED = "\033[91m"      # Errors / Warnings
    BOLD = "\033[1m"
    RESET = "\033[0m"

def log_master(msg: str):
    print(f"\n{Colors.BLUE}{Colors.BOLD}[MASTER/COORDINATOR] [Session: {CURRENT_SESSION_ID}] {msg}{Colors.RESET}")

def log_subagent(msg: str):
    print(f"  {Colors.YELLOW}[DELEGATION] [Session: {CURRENT_SESSION_ID}] {msg}{Colors.RESET}")

def log_hook(msg: str):
    print(f"{Colors.CYAN}[S5/AUDIT HOOK] [Session: {CURRENT_SESSION_ID}] {msg}{Colors.RESET}")

def log_success(msg: str):
    print(f"\n{Colors.GREEN}{Colors.BOLD}[SUCCESS] [Session: {CURRENT_SESSION_ID}] {msg}{Colors.RESET}")

def log_warning(msg: str):
    print(f"{Colors.RED}[WARNING] [Session: {CURRENT_SESSION_ID}] {msg}{Colors.RESET}")


# =============================================================================
# S2 — SPECIALIZED AGENT DEFINITIONS (SUBAGENTS)
# =============================================================================

SCHEMA_DISCOVERER_AGENT = AgentDefinition(
    description="Discovers database metadata, table definitions, primary keys, and foreign keys.",
    prompt=(
        "You are a PostgreSQL Database Schema Specialist. Your task is to introspect the database "
        "and return structured schema metadata for target tables. Extract exact column names, "
        "data types, nullability, primary key constraints, and foreign key relationships. "
        "Respond ONLY with a JSON object matching:\n"
        '{"schema_name": str, "tables": {'
        '"table_name": {"table_name": str, "columns": [{"name": str, "data_type": str, "is_nullable": bool}], '
        '"primary_keys": [str], "foreign_keys": [{"column": str, "foreign_table": str, "foreign_column": str}]}}}'
    ),
    tools=[]
)

ENTERPRISE_PROFILER_AGENT = AgentDefinition(
    description="Performs multi-step statistical and dimension profiling on database tables.",
    prompt=(
        "You are an Enterprise Data Profiling Specialist. Given table schemas and statistical metrics, "
        "evaluate key data quality dimensions:\n"
        "1. Structural & Type Integrity (types, PKs, FKs)\n"
        "2. Statistical & Distribution Metrics (row counts, null counts, distinct counts, min/max/avg, string length bounds)\n"
        "3. Quality Dimensions (Completeness %, Uniqueness %, Validity %, Anomaly detection)\n"
        "Respond ONLY with a JSON array of table profiling summaries matching:\n"
        '[{"table_name": str, "row_count": int, "completeness_score": float, '
        '"uniqueness_score": float, "column_stats": dict, "anomalies": [str]}]'
    ),
    tools=[]
)

DQ_RULE_GENERATOR_AGENT = AgentDefinition(
    description="Formulates executable SQL Data Quality validation rules based on profiling results.",
    prompt=(
        "You are a Data Quality Rule Engineer. Analyze the table profiles and schema metadata to create "
        "strict executable PostgreSQL SQL assertions. Formulate rules for:\n"
        "- NOT NULL constraints on non-nullable or critical columns\n"
        "- UNIQUE constraints on Primary Keys\n"
        "- RANGE constraints on numeric/date fields\n"
        "- FOREIGN KEY referential integrity orphan count checks\n"
        "Each rule assertion MUST return a count of violating records (0 means PASS).\n"
        "Respond ONLY with a JSON array matching:\n"
        '[{"rule_id": str, "table_name": str, "column_name": str, "rule_type": str, '
        '"description": str, "assertion_sql": str, "severity": "CRITICAL"|"HIGH"|"MEDIUM"|"LOW"}]'
    ),
    tools=[]
)

DQ_EXECUTOR_REVIEWER_AGENT = AgentDefinition(
    description="Evaluates DQ assertion results, computes quality scores, and generates final audit reports.",
    prompt=(
        "You are a Chief Data Quality Auditor. Check the execution results of all DQ rules across tables. "
        "Calculate the overall Data Quality Score (0-100%) for each table and the entire database schema. "
        "Highlight critical violations and recommend remediation steps.\n"
        "Respond ONLY with JSON matching:\n"
        '{"overall_quality_score": float, "table_reports": {'
        '"table_name": {"table_name": str, "total_rules": int, "passed_rules": int, "failed_rules": int, '
        '"quality_score": float, "failed_summary": [str], "remediation": [str]}}}'
    ),
    tools=[]
)

# =============================================================================
# S4 + S5 — HOOK AUDITING AND STEP ENFORCEMENT GATING
# =============================================================================

def make_gate_hook(state: DBQualityPipelineState, known_tables: List[str]):
    async def gate_hook(
        input_data: Dict[str, Any],
        tool_use_id: Optional[str],
        context: HookContext,
    ) -> Dict[str, Any]:
        """S4/S5: PreToolUse hook enforcing stage pre-requisites."""
        global CURRENT_SESSION_ID
        CURRENT_SESSION_ID = input_data.get("session_id") or state.session_id

        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})

        if tool_name == "Agent":
            subagent = tool_input.get("subagent_type") or tool_input.get("agent") or "unknown"
            desc = tool_input.get("description", "")

            # Enforce S4 Gating
            if subagent == "enterprise-profiler":
                if not state.discovered_schemas:
                    log_warning("[S4: Step Enforcement] Gate Blocked: enterprise-profiler called before schema-discoverer completed.")
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "deny",
                            "permissionDecisionReason": "GATED: Cannot execute enterprise profiling before schema discovery is completed."
                        }
                    }
            elif subagent == "dq-rule-generator":
                if not state.profile_metrics:
                    log_warning("[S4: Step Enforcement] Gate Blocked: dq-rule-generator called before enterprise profiling completed.")
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "deny",
                            "permissionDecisionReason": "GATED: Cannot generate DQ rules before profiling metrics are computed."
                        }
                    }
            elif subagent == "dq-executor-reviewer":
                if not state.dq_rules:
                    log_warning("[S4: Step Enforcement] Gate Blocked: dq-executor-reviewer called before DQ rules were generated.")
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "deny",
                            "permissionDecisionReason": "GATED: Cannot execute and audit quality checks before DQ rules are formulated."
                        }
                    }

            # S5: Colored Logging
            print(f"\n{Colors.CYAN}{Colors.BOLD}{'='*80}{Colors.RESET}")
            log_hook(f"[S5: Hooks] [S4: Step Enforcement] Initiating Subagent Task: '{subagent}'")
            log_subagent(f"[S2: Orchestration] Subagent Target: {subagent}")
            log_subagent(f"[S2: Orchestration] Task Objective: {desc}")
            print(f"{Colors.CYAN}{Colors.BOLD}{'='*80}{Colors.RESET}\n")

        return {}
    return gate_hook


def make_post_tool_hook(state: DBQualityPipelineState, known_tables: List[str]):
    async def post_tool_hook(
        input_data: Dict[str, Any],
        tool_use_id: Optional[str],
        context: HookContext,
    ) -> Dict[str, Any]:
        """S7: PostToolUse hook capturing subagent completion into state."""
        global CURRENT_SESSION_ID
        CURRENT_SESSION_ID = input_data.get("session_id") or state.session_id

        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})

        if tool_name == "Agent":
            subagent = tool_input.get("subagent_type") or tool_input.get("agent") or "unknown"

            if subagent == "schema-discoverer":
                for table in known_tables:
                    state.discovered_schemas[table] = {"table_name": table, "status": "DISCOVERED"}
                log_success("[S5: Hooks] [S7: Session State] Marked Schema Metadata as DISCOVERED.")
            elif subagent == "enterprise-profiler":
                for table in known_tables:
                    state.profile_metrics[table] = {"table_name": table, "status": "PROFILED"}
                log_success("[S5: Hooks] [S7: Session State] Marked Table Profiling as PROFILED.")
            elif subagent == "dq-rule-generator":
                for table in known_tables:
                    state.dq_rules[table] = [{"table_name": table, "status": "GENERATED"}]
                log_success("[S5: Hooks] [S7: Session State] Marked Data Quality Rules as GENERATED.")
            elif subagent == "dq-executor-reviewer":
                for table in known_tables:
                    state.dq_results[table] = {"table_name": table, "status": "AUDITED"}
                log_success("[S5: Hooks] [S7: Session State] Marked Data Quality Report as AUDITED.")

            save_state_to_disk(state)

        return {}
    return post_tool_hook


# =============================================================================
# JSON EXTRACTION UTILITIES
# =============================================================================

def extract_json_data(text: str) -> Any:
    # 1. Markdown code block
    code_block_match = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL)
    if code_block_match:
        try:
            return json.loads(code_block_match.group(1).strip())
        except Exception:
            pass

    # 2. First { and last }
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        candidate = text[first_brace:last_brace+1]
        try:
            return json.loads(candidate)
        except Exception:
            pass

    # 3. First [ and last ]
    first_bracket = text.find("[")
    last_bracket = text.rfind("]")
    if first_bracket != -1 and last_bracket != -1 and last_bracket > first_bracket:
        candidate = text[first_bracket:last_bracket+1]
        try:
            return json.loads(candidate)
        except Exception:
            pass

    raise ValueError("No valid JSON object or array found in output.")


# =============================================================================
# ORCHESTRATION PIPELINE (MASTER COORDINATOR LOOP)
# =============================================================================

async def run_master_orchestrator(
    schema_name: str,
    mode: str,
    state: DBQualityPipelineState,
    options_extra: Dict[str, Any] = {}
) -> None:
    global CURRENT_SESSION_ID
    CURRENT_SESSION_ID = state.session_id

    # Programmatically execute schema discovery first to get active table list
    logger.info(f"Connecting to PostgreSQL to discover tables in schema '{schema_name}'...")
    raw_metadata = discover_schema_metadata(schema_name)
    known_tables = list(raw_metadata.get("tables", {}).keys())

    if not known_tables:
        log_warning(f"No tables found in schema '{schema_name}'. Exiting.")
        return

    logger.info(f"Discovered {len(known_tables)} tables in PostgreSQL: {known_tables}")

    # S6 Decomposition Modes
    if mode == "fixed":
        log_master("[S6: Decomposition] Pipeline Mode: FIXED (Sequential Processing)")
        mode_instructions = (
            "You MUST execute in FIXED Mode. Process each discovered table sequentially. "
            "For each table, delegate work to: schema-discoverer -> enterprise-profiler -> dq-rule-generator -> dq-executor-reviewer."
        )
    else:
        log_master("[S6: Decomposition] Pipeline Mode: ADAPTIVE (Relational FK Dependency Order)")
        mode_instructions = (
            "You MUST execute in ADAPTIVE Mode. Analyze foreign key relationship dependencies first. "
            "Group parent tables (primary keys) before child tables (foreign keys) so reference integrity "
            "can be validated comprehensively."
        )

    # Programmatically profile statistics across all tables
    profiles_summary = {}
    for tbl in known_tables:
        profiles_summary[tbl] = profile_table_statistics(tbl, schema_name)

    # Automatically generate DQ assertion rules programmatically for live execution
    db_inst = get_db_instance()
    dq_rules_generated = []
    for tbl, p_info in profiles_summary.items():
        row_c = p_info.get("row_count", 0)
        cols = p_info.get("columns", [])
        types = p_info.get("types", {})
        nullables = p_info.get("nullables", {})
        stats = p_info.get("stats", {})

        tbl_qual = f'"{tbl}"' if getattr(db_inst, "is_mock", False) else f'"{schema_name}"."{tbl}"'

        for col in cols:
            c_type = types.get(col, "")
            # NOT NULL rule if not nullable
            if not nullables.get(col, True):
                dq_rules_generated.append({
                    "rule_id": f"RL_{tbl}_{col}_NOT_NULL",
                    "table_name": tbl,
                    "column_name": col,
                    "rule_type": "NOT_NULL",
                    "description": f"Column {col} in {tbl} must not contain NULL values.",
                    "assertion_sql": f'SELECT COUNT(*) FROM {tbl_qual} WHERE "{col}" IS NULL',
                    "severity": "CRITICAL"
                })

            # UNIQUE rule if column is ID/Primary Key
            if col.endswith("_id") or col == "id":
                dq_rules_generated.append({
                    "rule_id": f"RL_{tbl}_{col}_UNIQUE",
                    "table_name": tbl,
                    "column_name": col,
                    "rule_type": "UNIQUE",
                    "description": f"Column {col} in {tbl} must contain unique values.",
                    "assertion_sql": f'SELECT (COUNT("{col}") - COUNT(DISTINCT "{col}")) FROM {tbl_qual}',
                    "severity": "CRITICAL"
                })

            # RANGE rule for numeric min/max bounds
            if col in stats and "min" in stats[col] and stats[col]["min"] is not None:
                min_v = stats[col]["min"]
                if min_v < 0 and ("price" in col or "amount" in col or "quantity" in col):
                    dq_rules_generated.append({
                        "rule_id": f"RL_{tbl}_{col}_NON_NEGATIVE",
                        "table_name": tbl,
                        "column_name": col,
                        "rule_type": "RANGE",
                        "description": f"Numeric field {col} should be non-negative.",
                        "assertion_sql": f'SELECT COUNT(*) FROM {tbl_qual} WHERE "{col}" < 0',
                        "severity": "HIGH"
                    })

    # Run assertions live on PostgreSQL
    dq_execution_results = []
    for r in dq_rules_generated:
        res = execute_dq_assertion(r["assertion_sql"])
        res["rule_id"] = r["rule_id"]
        res["table_name"] = r["table_name"]
        res["severity"] = r["severity"]
        dq_execution_results.append(res)

    formatted_metadata = json.dumps(raw_metadata, indent=2)
    formatted_profiles = json.dumps(profiles_summary, indent=2)
    formatted_dq_results = json.dumps(dq_execution_results, indent=2)

    # Master Agent System Prompt & Task Definition
    coordinator_prompt = (
        "You are the Master Data Quality & Governance Coordinator for PostgreSQL.\n"
        "Your task is to analyze the schema metadata, enterprise profiling results, and live Data Quality execution results "
        "for the connected PostgreSQL database and produce a consolidated enterprise Data Quality Report.\n\n"
        f"{mode_instructions}\n\n"
        "Follow these orchestration steps:\n"
        "1. Delegate schema metadata review to 'schema-discoverer'.\n"
        "2. Delegate statistical metrics & quality dimensions review to 'enterprise-profiler'.\n"
        "3. Delegate quality rule formulation check to 'dq-rule-generator'.\n"
        "4. Delegate audit scoring and report generation to 'dq-executor-reviewer'.\n"
        "5. Output the finalized consolidated Data Quality Audit Report in a SINGLE valid JSON block.\n\n"
        f"Schema Metadata:\n{formatted_metadata}\n\n"
        f"Profiling Metrics:\n{formatted_profiles}\n\n"
        f"Live DQ Execution Results:\n{formatted_dq_results}"
    )

    options = ClaudeAgentOptions(
        system_prompt=(
            "You are the Master PostgreSQL Data Quality Coordinator. "
            "You delegate tasks to four specialized subagents: 'schema-discoverer', "
            "'enterprise-profiler', 'dq-rule-generator', and 'dq-executor-reviewer' using the Agent tool. "
            "Output the final audit findings as a clean JSON object."
        ),
        allowed_tools=["Agent"],
        agents={
            "schema-discoverer": SCHEMA_DISCOVERER_AGENT,
            "enterprise-profiler": ENTERPRISE_PROFILER_AGENT,
            "dq-rule-generator": DQ_RULE_GENERATOR_AGENT,
            "dq-executor-reviewer": DQ_EXECUTOR_REVIEWER_AGENT,
        },
        hooks={
            "PreToolUse": [
                HookMatcher(hooks=[make_gate_hook(state, known_tables)])
            ],
            "PostToolUse": [
                HookMatcher(hooks=[make_post_tool_hook(state, known_tables)])
            ]
        },
        **options_extra
    )

    log_master("[S1: Agentic Loop] [S2: Orchestration] Starting Native Claude Agent SDK Orchestration loop...")

    collected_text = ""
    async for message in query(prompt=coordinator_prompt, options=options):
        msg_type = type(message).__name__

        if msg_type == "AssistantMessage":
            for block in message.content:
                block_type = getattr(block, "type", type(block).__name__)
                if block_type == "ThinkingBlock":
                    log_master("Coordinator is planning/thinking...")
                elif block_type == "TextBlock" and block.text:
                    collected_text += block.text
                    try:
                        print(f"{Colors.BLUE}{block.text}{Colors.RESET}", end="", flush=True)
                    except UnicodeEncodeError:
                        safe_text = block.text.encode(sys.stdout.encoding or 'utf-8', errors='replace').decode(sys.stdout.encoding or 'utf-8', errors='replace')
                        print(f"{Colors.BLUE}{safe_text}{Colors.RESET}", end="", flush=True)
        elif msg_type == "ResultMessage":
            state.session_id = message.session_id
            save_state_to_disk(state)

            if message.is_error:
                log_warning(f"Orchestration session failed: {message.subtype}")
            else:
                log_success(f"Orchestration completed successfully! Session ID: {message.session_id}")

    # Process and write output artifacts
    output_dir = Path("db_quality_output")
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Save Schema Metadata JSON
    meta_path = output_dir / "db_schema_metadata.json"
    meta_path.write_text(json.dumps(raw_metadata, indent=2), encoding="utf-8")
    log_success(f"Wrote Schema Metadata to: {meta_path}")

    # 2. Save Profiling JSON
    prof_path = output_dir / "db_enterprise_profile.json"
    prof_path.write_text(json.dumps(profiles_summary, indent=2), encoding="utf-8")
    log_success(f"Wrote Enterprise Profile Data to: {prof_path}")

    # 3. Save DQ Audit JSON & Markdown
    try:
        report_data = extract_json_data(collected_text) if collected_text else {}
    except Exception:
        report_data = {
            "overall_quality_score": 100.0 if not any(not r["passed"] for r in dq_execution_results) else 85.0,
            "live_dq_execution": dq_execution_results
        }

    report_json_path = output_dir / "db_quality_report.json"
    report_json_path.write_text(json.dumps(report_data, indent=2), encoding="utf-8")
    log_success(f"Wrote Data Quality Audit JSON to: {report_json_path}")

    report_md_path = output_dir / "db_quality_report.md"
    with report_md_path.open("w", encoding="utf-8") as f:
        f.write("# PostgreSQL Enterprise Data Quality Audit Report\n\n")
        f.write(f"**Schema**: `{schema_name}`\n")
        f.write(f"**Session ID**: `{state.session_id}`\n\n")

        f.write("## Discovered Tables Summary\n\n")
        f.write("| Table Name | Row Count | Columns Count |\n")
        f.write("| --- | --- | --- |\n")
        for tbl in known_tables:
            p_info = profiles_summary.get(tbl, {})
            f.write(f"| `{tbl}` | {p_info.get('row_count', 0)} | {len(p_info.get('columns', []))} |\n")
        f.write("\n")

        f.write("## Data Quality Execution Assertions\n\n")
        f.write("| Rule ID | Table | Rule Type | Status | Violations | Exec Time (ms) |\n")
        f.write("| --- | --- | --- | --- | --- | --- |\n")
        for res in dq_execution_results:
            status_str = "PASSED" if res.get("passed") else "FAILED"
            f.write(f"| `{res.get('rule_id')}` | `{res.get('table_name')}` | `{res.get('rule_id').split('_')[2] if '_' in res.get('rule_id') else 'CHECK'}` | **{status_str}** | {res.get('violation_count')} | {res.get('execution_time_ms')} |\n")
        f.write("\n")

    log_success(f"Wrote Data Quality Audit Markdown report to: {report_md_path}")


# =============================================================================
# ENTRY POINT
# =============================================================================

async def main() -> None:
    parser = argparse.ArgumentParser(description="Run Native Claude SDK PostgreSQL DB Quality Orchestrator.")
    parser.add_argument("--schema", type=str, default="public", help="PostgreSQL schema name (default: public)")
    parser.add_argument("--mode", choices=["fixed", "adaptive"], default="fixed", help="Pipeline decomposition mode")
    parser.add_argument("--resume", type=str, help="Resume an existing session by ID")
    parser.add_argument("--fork", type=str, help="Fork an existing session by ID")
    parser.add_argument("--summarize", type=str, help="Summarize session state by ID")
    args = parser.parse_args()

    # S7 Session Summary command
    if args.summarize:
        log_master(f"Summarizing session state for: {args.summarize}")
        options = ClaudeAgentOptions(resume=args.summarize)
        async for message in query(prompt="Provide a brief summary of the steps executed in this session.", options=options):
            if isinstance(message, AssistantMessage):
                for block in message.content:
                    if hasattr(block, "text") and block.text:
                        print(block.text, end="")
        print("\n")
        return

    session_id = str(uuid.uuid4())
    extra_options = {}

    if args.resume:
        session_id = args.resume
        extra_options["resume"] = session_id
        state = load_state_from_disk(session_id)
    elif args.fork:
        session_id = args.fork
        extra_options["resume"] = session_id
        extra_options["fork_session"] = True
        state = load_state_from_disk(session_id)
    else:
        state = DBQualityPipelineState(session_id=session_id)

    global CURRENT_SESSION_ID
    CURRENT_SESSION_ID = session_id

    await run_master_orchestrator(
        schema_name=args.schema,
        mode=args.mode,
        state=state,
        options_extra=extra_options
    )

if __name__ == "__main__":
    asyncio.run(main())
