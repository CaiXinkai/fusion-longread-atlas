"""AST validation for model-produced SQLite SELECT statements."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlglot import exp, parse
from sqlglot.errors import ParseError

from .catalog import SAFE_SCHEMA


class SQLValidationError(ValueError):
    pass


@dataclass(frozen=True)
class ValidatedSQL:
    sql: str
    parameters: tuple[Any, ...]
    tables: tuple[str, ...]
    query_fingerprint_material: str


FORBIDDEN_FUNCTIONS = {
    "load_extension", "readfile", "writefile", "fts3_tokenizer",
    "sqlite_compileoption_get", "sqlite_compileoption_used",
}


class SQLValidator:
    def __init__(self, max_joins: int = 6, max_subqueries: int = 5):
        self.max_joins = max_joins
        self.max_subqueries = max_subqueries

    def validate(self, sql: str, parameters: list[Any] | tuple[Any, ...]) -> ValidatedSQL:
        if not isinstance(sql, str) or not sql.strip():
            raise SQLValidationError("SQL is empty")
        if len(sql) > 12_000:
            raise SQLValidationError("SQL exceeds the maximum length")
        try:
            statements = parse(sql, read="sqlite")
        except ParseError as exc:
            raise SQLValidationError("SQL could not be parsed") from exc
        if len(statements) != 1:
            raise SQLValidationError("Exactly one SQL statement is allowed")
        tree = statements[0]
        if not isinstance(tree, exp.Query):
            raise SQLValidationError("Only SELECT/WITH queries are allowed")

        forbidden_types = (
            exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Alter,
            exp.Command, exp.Transaction, exp.Commit, exp.Rollback,
        )
        if any(isinstance(node, forbidden_types) for node in tree.walk()):
            raise SQLValidationError("SQL contains a forbidden operation")

        joins = list(tree.find_all(exp.Join))
        if len(joins) > self.max_joins:
            raise SQLValidationError("SQL contains too many joins")
        for join in joins:
            kind = str(join.args.get("kind") or "").upper()
            on_expression = join.args.get("on")
            if (
                kind == "CROSS"
                or (on_expression is None and join.args.get("using") is None)
                or (isinstance(on_expression, exp.Boolean) and on_expression.this is True)
            ):
                raise SQLValidationError("Cross or unconstrained joins are not allowed")
        if len(list(tree.find_all(exp.Subquery))) > self.max_subqueries:
            raise SQLValidationError("SQL contains too many subqueries")

        cte_names = {
            cte.alias_or_name.lower()
            for cte in tree.find_all(exp.CTE)
            if cte.alias_or_name
        }
        aliases: dict[str, str] = {}
        tables: list[str] = []
        for table in tree.find_all(exp.Table):
            name = table.name.lower()
            if name in cte_names:
                continue
            if name not in SAFE_SCHEMA:
                raise SQLValidationError(f"Table is not allowed: {name}")
            tables.append(name)
            aliases[(table.alias or name).lower()] = name
        if not tables:
            raise SQLValidationError("Query must reference an approved table")

        for star in tree.find_all(exp.Star):
            parent = star.parent
            if not isinstance(parent, exp.Count):
                raise SQLValidationError("SELECT * is not allowed")

        all_allowed_columns = set().union(*(set(SAFE_SCHEMA[name]) for name in tables))
        for column in tree.find_all(exp.Column):
            name = column.name
            if name == "*":
                continue
            qualifier = (column.table or "").lower()
            if qualifier:
                table_name = aliases.get(qualifier)
                # CTE/projection aliases cannot be mapped to base columns here;
                # SQLite authorizer remains the final column-level guard.
                if table_name and name not in SAFE_SCHEMA[table_name]:
                    raise SQLValidationError(f"Column is not allowed: {qualifier}.{name}")
            elif name not in all_allowed_columns:
                # Permit references to computed select aliases in ORDER/HAVING.
                select_aliases = {item.alias for item in tree.find_all(exp.Alias) if item.alias}
                if name not in select_aliases:
                    raise SQLValidationError(f"Column is not allowed: {name}")

        for function in tree.find_all(exp.Func):
            function_name = function.sql_name().lower()
            if function_name == "anonymous":
                function_name = str(function.name).lower()
            if function_name in FORBIDDEN_FUNCTIONS:
                raise SQLValidationError(f"Function is not allowed: {function_name}")

        # Free-text values supplied by a user must travel separately from SQL.
        # Numeric constants remain available for LIMIT and scientific formulae.
        if any(literal.is_string for literal in tree.find_all(exp.Literal)):
            raise SQLValidationError("String values must use placeholders")

        placeholders = list(tree.find_all(exp.Placeholder))
        clean_parameters = tuple(parameters or ())
        if len(placeholders) != len(clean_parameters):
            raise SQLValidationError("Placeholder and parameter counts differ")
        for value in clean_parameters:
            if not isinstance(value, (str, int, float, bool, type(None))):
                raise SQLValidationError("SQL parameters must be scalar JSON values")
            if isinstance(value, str) and len(value) > 500:
                raise SQLValidationError("A SQL parameter is too long")

        normalized = tree.sql(dialect="sqlite", pretty=False)
        return ValidatedSQL(
            sql=normalized,
            parameters=clean_parameters,
            tables=tuple(sorted(set(tables))),
            query_fingerprint_material=normalized + "|" + repr(clean_parameters),
        )
