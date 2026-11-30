"""OpenAPI wire-shape inspection, /v1/matches/demo/schema auditing, and SQL builders.

All historical query payloads and demo SQL projections are derived from actual captured
OpenAPI and schema documents rather than guessed routes or invented column names.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

from .budget import (
    BoundedHttpClient,
    DiskCache,
    atomic_write_bytes,
    atomic_write_json,
    utc_now,
)
from .decoding import ItemCatalog

DEFAULT_API_BASE = "https://api.deadlock-api.com"
# Current Deadlock API serves assets on the SAME host (/v1/assets/*); assets.deadlock-api.com DNS is obsolete.
DEFAULT_ASSETS_BASE = DEFAULT_API_BASE

PATH_OPENAPI = "/openapi.json"
PATH_DEMO_SCHEMA = "/v1/matches/demo/schema"
PATH_DEMO_QUERY = "/v1/matches/demo/query"
PATH_DEMO_QUERY_JOB = "/v1/matches/demo/query/{job_id}"
PATH_DEMO_LIVE_QUERY = "/v1/matches/demo/live/query"
PATH_LIVE_URLS = "/v1/matches/live/urls"
PATH_MATCHES_METADATA = "/v1/matches/metadata"
PATH_MATCH_METADATA_BY_ID = "/v1/matches/{match_id}/metadata"
PATH_MATCH_SALTS_BY_ID = "/v1/matches/{match_id}/salts"
PATH_RECENTLY_FETCHED = "/v1/matches/recently-fetched"
PATH_ASSETS_ITEMS = "/v1/assets/items"
PATH_ASSETS_HEROES = "/v1/assets/heroes"
PATH_ASSETS_CLIENT_VERSIONS = "/v1/assets/client-versions"
PATH_PATCHES_V2 = "/v2/patches"

TARGET_ENDPOINTS = (
    PATH_DEMO_SCHEMA,
    PATH_DEMO_QUERY,
    PATH_DEMO_QUERY_JOB,
    PATH_DEMO_LIVE_QUERY,
    PATH_LIVE_URLS,
    PATH_MATCHES_METADATA,
    PATH_MATCH_METADATA_BY_ID,
    PATH_MATCH_SALTS_BY_ID,
    PATH_RECENTLY_FETCHED,
    PATH_ASSETS_ITEMS,
    PATH_ASSETS_HEROES,
    PATH_ASSETS_CLIENT_VERSIONS,
    PATH_PATCHES_V2,
)

# Already verified by deadlock_live/api.py in production live streams.
CONTROLLER_CORE_FIELDS: dict[str, str] = {
    "team": "m_iTeamNum",
    "hero_id": "m_PlayerDataGlobal__m_nHeroID",
    "lobby_slot": "m_unLobbyPlayerSlot",
    "souls": "m_PlayerDataGlobal__m_iGoldNetWorth",
    "kills": "m_PlayerDataGlobal__m_iPlayerKills",
    "deaths": "m_PlayerDataGlobal__m_iDeaths",
    "assists": "m_PlayerDataGlobal__m_iPlayerAssists",
}

# Candidate v2 fields from schema; ONLY projected when verified in /v1/matches/demo/schema.
# Semantic labels (e.g. whether m_iGold is unspent currency or m_bAlive matches pawn lifeState)
# remain raw/unverified until proven empirically on purchase/death transitions.
CONTROLLER_CANDIDATE_FIELDS: dict[str, str] = {
    "controller_alive_raw": "m_PlayerDataGlobal__m_bAlive",
    "controller_respawn_time": "m_PlayerDataGlobal__m_flRespawnTime",
    "controller_health": "m_PlayerDataGlobal__m_iHealth",
    "controller_health_max": "m_PlayerDataGlobal__m_iHealthMax",
    "controller_gold_raw": "m_PlayerDataGlobal__m_iGold",
    "upgrade_item_ids": "m_PlayerDataGlobal__m_vecAbilityUpgradeState__m_ItemID",
    "upgrade_info": "m_PlayerDataGlobal__m_vecAbilityUpgradeState__m_nUpgradeInfo",
    "controller_upgrades_raw": "m_PlayerDataGlobal__m_vecUpgrades",
    "pawn_handle": "m_hPawn",
    "hero_pawn_handle": "m_hHeroPawn",
    "assigned_hero_handle": "m_hAssignedHero",
    "player_pawn_handle": "m_hPlayerPawn",
    "connected_state": "m_iConnected",
}

PAWN_CANDIDATE_FIELDS: dict[str, str] = {
    "pawn_life_state": "m_lifeState",
    "pawn_death_time": "m_flDeathTime",
    "pawn_respawn_time": "m_flRespawnTime",
    "pawn_health": "m_iHealth",
    "pawn_max_health": "m_iMaxHealth",
    "pawn_team": "m_iTeamNum",
    "pawn_hero_id": "m_nHeroID",
    "pawn_controller_handle": "m_hController",
    "pawn_default_controller_handle": "m_hDefaultController",
    "pawn_original_controller_handle": "m_hOriginalController",
    "pawn_abilities": "m_CCitadelAbilityComponent__m_vecAbilities",
    "pawn_consumed_component_ids": "m_CCitadelAbilityComponent__m_vecConsumedComponents__m_unComponentID",
    "pawn_deduced_lane": "m_nDeducedLane",
}

CONTROLLER_SCALAR_TRANSITION_ALIASES: tuple[str, ...] = (
    "deaths",
    "controller_alive_raw",
    "controller_respawn_time",
    "pawn_handle",
    "hero_pawn_handle",
    "connected_state",
)

CONTROLLER_LIST_TRANSITION_ALIASES: tuple[str, ...] = (
    "upgrade_item_ids",
    "controller_upgrades_raw",
)

VALID_LIST_TRANSITION_MODES: frozenset[str] = frozenset({"cast_varchar", "array_length"})

PAWN_SCALAR_TRANSITION_ALIASES: tuple[str, ...] = (
    "pawn_life_state",
    "pawn_death_time",
    "pawn_respawn_time",
)

CLOCK_CORE_FIELDS: dict[str, str] = {
    "game_start_time": "m_pGameRules__m_flGameStartTime",
    "clock_tick": "m_pGameRules__m_nMatchClockUpdateTick",
    "clock_seconds": "m_pGameRules__m_flMatchClockAtLastUpdate",
    "total_paused_ticks": "m_pGameRules__m_nTotalPausedTicks",
    "pause_start_tick": "m_pGameRules__m_nPauseStartTick",
    "paused": "m_pGameRules__m_bGamePaused",
    "server_paused": "m_pGameRules__m_bServerPaused",
}

CLOCK_CANDIDATE_FIELDS: dict[str, str] = {
    "game_state": "m_pGameRules__m_eGameState",
    "game_end_time": "m_pGameRules__m_flGameEndTime",
    "game_mode": "m_pGameRules__m_eGameMode",
    "match_mode": "m_pGameRules__m_eMatchMode",
    "midboss_kill_count": "m_pGameRules__m_iMidbossKillCount",
    "next_midboss_spawn_time": "m_pGameRules__m_tNextMidBossSpawnTime",
    "amber_rejuv_count": "m_pGameRules__m_iAmberRejuvCount",
    "sapphire_rejuv_count": "m_pGameRules__m_iSapphireRejuvCount",
    "koth_scoring_team": "m_pGameRules__m_nKothScoringTeam",
    "koth_cashin_started": "m_pGameRules__m_timeKothCashInStarted",
    "koth_give_up": "m_pGameRules__m_timeKothGiveUp",
}

IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
COLUMN_RE = re.compile(r"^[A-Za-z0-9_.\[\]-]+$")


class SchemaContractError(RuntimeError):
    """Raised when an API wire schema or demo table schema lacks required documentation."""


def _validate_identifier(name: str, kind: str) -> str:
    if not isinstance(name, str) or not IDENT_RE.fullmatch(name):
        raise SchemaContractError(f"Invalid SQL {kind} identifier: {name!r}")
    return name


def _validate_column(column: str) -> str:
    if not isinstance(column, str) or not COLUMN_RE.fullmatch(column) or '"' in column:
        raise SchemaContractError(f"Invalid SQL column name: {column!r}")
    return column


def resolve_openapi_ref(
    document: Mapping[str, Any],
    node: Any,
    *,
    _seen: frozenset[str] = frozenset(),
) -> Any:
    """Resolve JSON pointer ``$ref`` and flatten ``allOf`` inside an OpenAPI document."""
    if not isinstance(node, Mapping):
        return node
    if "$ref" in node and isinstance(node["$ref"], str):
        ref = node["$ref"]
        if ref in _seen or not ref.startswith("#/"):
            return dict(node)
        target: Any = document
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if isinstance(target, Mapping) and part in target:
                target = target[part]
            else:
                return dict(node)
        resolved = resolve_openapi_ref(document, target, _seen=_seen | {ref})
        if isinstance(resolved, Mapping):
            merged = dict(resolved)
            for k, v in node.items():
                if k != "$ref" and k not in merged:
                    merged[k] = v
            return merged
        return resolved

    if "allOf" in node and isinstance(node["allOf"], list):
        merged_props: dict[str, Any] = {}
        merged_req: list[str] = []
        base: dict[str, Any] = {k: v for k, v in node.items() if k != "allOf"}
        for sub in node["allOf"]:
            resolved_sub = resolve_openapi_ref(document, sub, _seen=_seen)
            if isinstance(resolved_sub, Mapping):
                for prop_k, prop_v in (resolved_sub.get("properties") or {}).items():
                    merged_props[prop_k] = resolve_openapi_ref(document, prop_v, _seen=_seen)
                for req in resolved_sub.get("required") or []:
                    if req not in merged_req:
                        merged_req.append(req)
                if "type" in resolved_sub and "type" not in base:
                    base["type"] = resolved_sub["type"]
        if merged_props:
            base["properties"] = {**merged_props, **(base.get("properties") or {})}
        if merged_req:
            base["required"] = list(dict.fromkeys(merged_req + list(base.get("required") or [])))
        return base

    return dict(node)


def _summarize_schema_object(document: Mapping[str, Any], schema_node: Any) -> dict[str, Any]:
    resolved = resolve_openapi_ref(document, schema_node)
    if not isinstance(resolved, Mapping):
        return {"type": None}
    for combiner in ("oneOf", "anyOf"):
        if combiner in resolved and isinstance(resolved[combiner], list):
            variants = [_summarize_schema_object(document, item) for item in resolved[combiner]]
            non_null = [v for v in variants if v.get("type") != "null"]
            if len(non_null) == 1:
                return {**non_null[0], "nullable": True}
            return {combiner: variants}

    props_summary: dict[str, Any] = {}
    for prop_name, prop_node in (resolved.get("properties") or {}).items():
        prop_res = resolve_openapi_ref(document, prop_node)
        if not isinstance(prop_res, Mapping):
            props_summary[prop_name] = {"type": None}
            continue
        item_info = None
        if prop_res.get("type") == "array" and "items" in prop_res:
            item_res = resolve_openapi_ref(document, prop_res["items"])
            item_info = item_res.get("type") if isinstance(item_res, Mapping) else None
        # Handle OpenAPI 3.1 nullable anyOf/oneOf on property level
        prop_type = prop_res.get("type")
        prop_enum = prop_res.get("enum")
        for combiner in ("anyOf", "oneOf"):
            if combiner in prop_res and isinstance(prop_res[combiner], list):
                sub_types = []
                for sub in prop_res[combiner]:
                    sub_r = resolve_openapi_ref(document, sub)
                    if isinstance(sub_r, Mapping):
                        if sub_r.get("type") and sub_r.get("type") != "null":
                            sub_types.append(sub_r["type"])
                        if sub_r.get("enum") and not prop_enum:
                            prop_enum = sub_r["enum"]
                        if sub_r.get("type") == "array" and "items" in sub_r and item_info is None:
                            item_r = resolve_openapi_ref(document, sub_r["items"])
                            item_info = item_r.get("type") if isinstance(item_r, Mapping) else None
                if sub_types and prop_type is None:
                    prop_type = sub_types[0] if len(sub_types) == 1 else sub_types
        props_summary[prop_name] = {
            "type": prop_type,
            "items_type": item_info,
            "enum": prop_enum,
            "format": prop_res.get("format"),
            "default": prop_res.get("default"),
        }
    return {
        "type": resolved.get("type"),
        "required": list(resolved.get("required") or []),
        "properties": props_summary,
        "enum": resolved.get("enum"),
    }


class OpenApiWireAdapter:
    """Inspect an OpenAPI 3.x document and construct verified wire requests."""

    def __init__(self, spec: Mapping[str, Any], *, source_url: str = DEFAULT_API_BASE + PATH_OPENAPI):
        if not isinstance(spec, Mapping) or "paths" not in spec:
            raise SchemaContractError("Invalid OpenAPI document: missing top-level 'paths'")
        self.spec = dict(spec)
        self.source_url = source_url

    @property
    def paths(self) -> Mapping[str, Any]:
        raw = self.spec.get("paths")
        return raw if isinstance(raw, Mapping) else {}

    def get_operation(self, path: str, method: str) -> dict[str, Any] | None:
        item = self.paths.get(path)
        if not isinstance(item, Mapping):
            return None
        op = item.get(method.lower())
        if not isinstance(op, Mapping):
            return None
        path_params = list(item.get("parameters") or [])
        op_params = list(op.get("parameters") or [])
        merged = dict(op)
        merged["parameters"] = [
            resolve_openapi_ref(self.spec, p) for p in (path_params + op_params)
        ]
        return merged

    def inspect_operation(self, path: str, method: str) -> dict[str, Any]:
        op = self.get_operation(path, method)
        if op is None:
            return {"exists": False, "path": path, "method": method.upper()}
        query_params: dict[str, Any] = {}
        path_params: list[str] = []
        for param in op.get("parameters") or []:
            if not isinstance(param, Mapping):
                continue
            name = param.get("name")
            loc = param.get("in")
            if not name:
                continue
            schema_summary = _summarize_schema_object(self.spec, param.get("schema") or {})
            if loc == "query":
                query_params[str(name)] = {
                    "required": bool(param.get("required", False)),
                    "type": schema_summary.get("type"),
                    "enum": schema_summary.get("enum"),
                    "default": schema_summary.get("default"),
                }
            elif loc == "path":
                path_params.append(str(name))

        req_body_info: dict[str, Any] | None = None
        if "requestBody" in op:
            rb = resolve_openapi_ref(self.spec, op["requestBody"])
            if isinstance(rb, Mapping):
                content = rb.get("content") or {}
                content_types = sorted(content.keys()) if isinstance(content, Mapping) else []
                json_schema = None
                for ct in ("application/json", "application/json; charset=utf-8"):
                    if isinstance(content, Mapping) and ct in content and isinstance(content[ct], Mapping):
                        json_schema = _summarize_schema_object(self.spec, content[ct].get("schema") or {})
                        break
                req_body_info = {
                    "required": bool(rb.get("required", False)),
                    "content_types": content_types,
                    "json_schema": json_schema,
                }

        responses_summary: dict[str, Any] = {}
        for status_code, resp_node in (op.get("responses") or {}).items():
            resp_res = resolve_openapi_ref(self.spec, resp_node)
            if not isinstance(resp_res, Mapping):
                continue
            content = resp_res.get("content") or {}
            ct_schemas: dict[str, Any] = {}
            if isinstance(content, Mapping):
                for ct, ct_obj in content.items():
                    if isinstance(ct_obj, Mapping) and "schema" in ct_obj:
                        ct_schemas[ct] = _summarize_schema_object(self.spec, ct_obj["schema"])
                    else:
                        ct_schemas[ct] = {}
            responses_summary[str(status_code)] = {
                "description": resp_res.get("description"),
                "content": ct_schemas,
            }

        return {
            "exists": True,
            "path": path,
            "method": method.upper(),
            "operation_id": op.get("operationId"),
            "summary": op.get("summary"),
            "path_params": path_params,
            "query_params": query_params,
            "request_body": req_body_info,
            "responses": responses_summary,
        }

    def summarize_target_endpoints(self) -> dict[str, Any]:
        demo_paths = sorted(p for p in self.paths if "/demo" in p)
        asset_paths = sorted(p for p in self.paths if "/assets/" in p)
        endpoints: dict[str, Any] = {}
        checks = [
            (PATH_DEMO_SCHEMA, "get"),
            (PATH_DEMO_QUERY, "post"),
            (PATH_DEMO_QUERY, "get"),
            (PATH_DEMO_QUERY_JOB, "get"),
            (PATH_DEMO_LIVE_QUERY, "get"),
            (PATH_LIVE_URLS, "get"),
            (PATH_MATCHES_METADATA, "get"),
            (PATH_MATCH_METADATA_BY_ID, "get"),
            (PATH_MATCH_SALTS_BY_ID, "get"),
            (PATH_RECENTLY_FETCHED, "get"),
            (PATH_ASSETS_ITEMS, "get"),
            (PATH_ASSETS_HEROES, "get"),
            (PATH_ASSETS_CLIENT_VERSIONS, "get"),
            (PATH_PATCHES_V2, "get"),
        ]
        for path, method in checks:
            key = f"{method.upper()} {path}"
            endpoints[key] = self.inspect_operation(path, method)
        return {
            "source_url": self.source_url,
            "openapi_version": self.spec.get("openapi"),
            "api_title": (self.spec.get("info") or {}).get("title") if isinstance(self.spec.get("info"), Mapping) else None,
            "api_version": (self.spec.get("info") or {}).get("version") if isinstance(self.spec.get("info"), Mapping) else None,
            "discovered_demo_paths": demo_paths,
            "discovered_asset_paths": asset_paths,
            "assets_catalog_paths": self.resolve_assets_catalog_paths(),
            "endpoints": endpoints,
        }

    def build_demo_schema_params(
        self,
        *,
        match_id: int | None = None,
        broadcast_url: str | None = None,
    ) -> dict[str, Any]:
        info = self.inspect_operation(PATH_DEMO_SCHEMA, "get")
        if not info["exists"]:
            raise SchemaContractError(f"Endpoint GET {PATH_DEMO_SCHEMA} not present in captured OpenAPI spec")
        qparams = info["query_params"]
        out: dict[str, Any] = {}
        if match_id is not None:
            if "match_id" in qparams:
                out["match_id"] = int(match_id)
            else:
                raise SchemaContractError(
                    f"GET {PATH_DEMO_SCHEMA} does not document query param 'match_id' "
                    f"(documented params: {sorted(qparams)})"
                )
        if broadcast_url is not None:
            if "broadcast_url" in qparams:
                out["broadcast_url"] = str(broadcast_url)
            else:
                raise SchemaContractError(
                    f"GET {PATH_DEMO_SCHEMA} does not document query param 'broadcast_url' "
                    f"(documented params: {sorted(qparams)})"
                )
        return out

    def build_historical_query_request(
        self,
        match_id: int,
        sql: str,
        *,
        preferred_formats: Sequence[str] = ("jsonl", "ndjson", "json", "csv"),
        extra_fields: Mapping[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Build (query_params, json_body) strictly from documented POST /v1/matches/demo/query schema."""
        if isinstance(match_id, bool) or not isinstance(match_id, int) or match_id <= 0:
            raise ValueError("match_id must be a positive integer")
        if not isinstance(sql, str) or not sql.strip():
            raise ValueError("sql must be a non-empty SQL query string")

        info = self.inspect_operation(PATH_DEMO_QUERY, "post")
        if not info["exists"]:
            raise SchemaContractError(f"Endpoint POST {PATH_DEMO_QUERY} not found in captured OpenAPI spec")

        query_params: dict[str, Any] = {}
        json_body: dict[str, Any] | None = None
        extra = dict(extra_fields or {})

        qparam_specs = info.get("query_params") or {}
        req_body = info.get("request_body") or {}
        body_schema = req_body.get("json_schema") if isinstance(req_body, Mapping) else None
        if isinstance(body_schema, Mapping) and not body_schema.get("properties"):
            for combiner in ("oneOf", "anyOf"):
                variants = body_schema.get(combiner)
                if isinstance(variants, list):
                    chosen_variant = next(
                        (
                            v for v in variants
                            if isinstance(v, Mapping)
                            and isinstance(v.get("properties"), Mapping)
                            and ("match_id" in v["properties"] or "match_ids" in v["properties"])
                        ),
                        None,
                    )
                    if chosen_variant is not None:
                        body_schema = chosen_variant
                        break
        body_props = (body_schema.get("properties") or {}) if isinstance(body_schema, Mapping) else {}
        body_required = set(body_schema.get("required") or []) if isinstance(body_schema, Mapping) else set()

        def _pick_format(prop_spec: Mapping[str, Any]) -> str | None:
            enum_vals = prop_spec.get("enum")
            if isinstance(enum_vals, list) and enum_vals:
                lower_map = {str(v).lower(): str(v) for v in enum_vals}
                for pref in preferred_formats:
                    if pref.lower() in lower_map:
                        return lower_map[pref.lower()]
                return None
            return None

        # Populate query parameters documented on POST /v1/matches/demo/query.
        if "match_id" in qparam_specs:
            query_params["match_id"] = int(match_id)
        elif "match_ids" in qparam_specs:
            query_params["match_ids"] = [int(match_id)]
        if "query" in qparam_specs:
            query_params["query"] = sql
        elif "sql" in qparam_specs:
            query_params["sql"] = sql
        for fmt_key in ("format", "output_format"):
            if fmt_key in qparam_specs:
                chosen = _pick_format(qparam_specs[fmt_key])
                if chosen is not None:
                    query_params[fmt_key] = chosen
        for k, v in extra.items():
            if k in qparam_specs:
                query_params[k] = v

        # Populate JSON body documented on POST /v1/matches/demo/query.
        if body_props:
            json_body = {}
            if "match_id" in body_props:
                json_body["match_id"] = int(match_id)
            elif "match_ids" in body_props:
                json_body["match_ids"] = [int(match_id)]
            if "query" in body_props:
                json_body["query"] = sql
            elif "sql" in body_props:
                json_body["sql"] = sql
            for fmt_key in ("format", "output_format"):
                if fmt_key in body_props:
                    chosen = _pick_format(body_props[fmt_key])
                    if chosen is not None:
                        json_body[fmt_key] = chosen
            for k, v in extra.items():
                if k in body_props:
                    json_body[k] = v

            missing_body = sorted(req for req in body_required if req not in json_body)
            if missing_body:
                raise SchemaContractError(
                    f"POST {PATH_DEMO_QUERY} requires undocumented/unmapped body fields {missing_body}; "
                    f"documented properties: {sorted(body_props)}"
                )

        missing_q = sorted(
            name for name, spec in qparam_specs.items()
            if spec.get("required") and name not in query_params
        )
        if missing_q:
            raise SchemaContractError(
                f"POST {PATH_DEMO_QUERY} requires unmapped query params {missing_q}; "
                f"documented params: {sorted(qparam_specs)}"
            )

        if not query_params and not json_body:
            raise SchemaContractError(
                f"POST {PATH_DEMO_QUERY} OpenAPI schema did not expose recognizable match_id/query fields"
            )
        return query_params, json_body

    def resolve_assets_catalog_paths(self) -> dict[str, str | None]:
        """Resolve same-host (or alternate OpenAPI) GET asset/patch paths strictly from the spec."""
        def _first_get(candidates: Sequence[str]) -> str | None:
            for candidate in candidates:
                if self.get_operation(candidate, "get") is not None:
                    return candidate
            return None

        return {
            "items_path": _first_get((PATH_ASSETS_ITEMS, "/v2/items", "/v1/items")),
            "heroes_path": _first_get((PATH_ASSETS_HEROES, "/v2/heroes", "/v1/heroes")),
            "client_versions_path": _first_get((PATH_ASSETS_CLIENT_VERSIONS, "/v1/client-versions")),
            "patches_path": _first_get((PATH_PATCHES_V2, "/v1/patches")),
        }


@dataclass(frozen=True)
class ColumnSpec:
    name: str
    data_type: str | None
    nullable: bool | None = None

    @property
    def is_binary_or_packed(self) -> bool:
        dtype = (self.data_type or "").lower()
        return any(tok in dtype for tok in ("binary", "list", "array", "struct", "fixedsize"))


@dataclass(frozen=True)
class TableSchema:
    name: str
    columns: dict[str, ColumnSpec]

    def get_column(self, col_name: str) -> ColumnSpec | None:
        if col_name in self.columns:
            return self.columns[col_name]
        lower = col_name.lower()
        for existing_name, spec in self.columns.items():
            if existing_name.lower() == lower:
                return spec
        return None


class DemoSchemaCatalog:
    """Normalized parser and capability auditor for /v1/matches/demo/schema payloads."""

    def __init__(self, tables: Mapping[str, TableSchema], *, metadata: Mapping[str, Any] | None = None):
        self.tables = dict(tables)
        self.metadata = dict(metadata or {})

    @classmethod
    def _parse_columns(cls, raw_columns: Any) -> dict[str, ColumnSpec]:
        cols: dict[str, ColumnSpec] = {}
        if isinstance(raw_columns, Mapping):
            # Case: {"m_iTeamNum": "Int32"} or {"m_iTeamNum": {"data_type": "Int32", "nullable": true}}
            for col_name, col_val in raw_columns.items():
                if isinstance(col_val, Mapping):
                    dtype = col_val.get("data_type") or col_val.get("type") or col_val.get("arrow_type")
                    nullable = col_val.get("nullable") if isinstance(col_val.get("nullable"), bool) else None
                    cols[str(col_name)] = ColumnSpec(name=str(col_name), data_type=str(dtype) if dtype is not None else None, nullable=nullable)
                else:
                    cols[str(col_name)] = ColumnSpec(name=str(col_name), data_type=str(col_val) if col_val is not None else None)
        elif isinstance(raw_columns, list):
            # Case: [{"name": "m_iTeamNum", "data_type": "Int32", "nullable": true}, ...]
            for item in raw_columns:
                if isinstance(item, Mapping):
                    name = item.get("name") or item.get("column") or item.get("column_name") or item.get("field")
                    if not name:
                        continue
                    dtype = item.get("data_type") or item.get("type") or item.get("arrow_type") or item.get("dataType")
                    nullable = item.get("nullable") if isinstance(item.get("nullable"), bool) else None
                    cols[str(name)] = ColumnSpec(name=str(name), data_type=str(dtype) if dtype is not None else None, nullable=nullable)
                elif isinstance(item, str):
                    cols[item] = ColumnSpec(name=item, data_type=None)
        return cols

    @classmethod
    def from_payload(cls, payload: Any) -> "DemoSchemaCatalog":
        """Normalize known JSON wrapper shapes returned by /v1/matches/demo/schema."""
        metadata: dict[str, Any] = {}
        tables: dict[str, TableSchema] = {}

        if isinstance(payload, Mapping):
            metadata["raw_top_level_keys"] = sorted(str(k) for k in payload.keys())
            for meta_key in ("match_id", "patch", "build", "game_version", "version", "schema_version", "demo_version"):
                if meta_key in payload:
                    metadata[meta_key] = payload[meta_key]

            container: Any = payload
            for wrapper_key in ("tables", "schema", "entities"):
                if wrapper_key in payload and isinstance(payload[wrapper_key], (Mapping, list)):
                    container = payload[wrapper_key]
                    metadata["wrapper_key"] = wrapper_key
                    break

            if isinstance(container, Mapping):
                for table_name, table_def in container.items():
                    if table_name in ("match_id", "patch", "build", "game_version", "version", "schema_version"):
                        continue
                    if isinstance(table_def, Mapping) and ("columns" in table_def or "fields" in table_def):
                        raw_cols = table_def.get("columns") if "columns" in table_def else table_def.get("fields")
                        cols = cls._parse_columns(raw_cols)
                    elif isinstance(table_def, (Mapping, list)):
                        cols = cls._parse_columns(table_def)
                    else:
                        continue
                    if cols:
                        tables[str(table_name)] = TableSchema(name=str(table_name), columns=cols)
            elif isinstance(container, list):
                for entry in container:
                    if not isinstance(entry, Mapping):
                        continue
                    tname = entry.get("table") or entry.get("table_name") or entry.get("name") or entry.get("entity")
                    raw_cols = entry.get("columns") if "columns" in entry else entry.get("fields")
                    if tname and raw_cols is not None:
                        cols = cls._parse_columns(raw_cols)
                        tables[str(tname)] = TableSchema(name=str(tname), columns=cols)
        elif isinstance(payload, list):
            metadata["raw_top_level_type"] = "list"
            for entry in payload:
                if not isinstance(entry, Mapping):
                    continue
                tname = entry.get("table") or entry.get("table_name") or entry.get("name") or entry.get("entity")
                raw_cols = entry.get("columns") if "columns" in entry else entry.get("fields")
                if tname and raw_cols is not None:
                    cols = cls._parse_columns(raw_cols)
                    tables[str(tname)] = TableSchema(name=str(tname), columns=cols)
        else:
            raise SchemaContractError(f"Unsupported /v1/matches/demo/schema payload type: {type(payload).__name__}")

        if not tables:
            raise SchemaContractError(
                f"Could not extract any entity tables from /v1/matches/demo/schema payload (metadata={metadata})"
            )
        return cls(tables, metadata=metadata)

    def find_table(self, name: str) -> TableSchema | None:
        if name in self.tables:
            return self.tables[name]
        lower = name.lower()
        for existing_name, table in self.tables.items():
            if existing_name.lower() == lower:
                return table
        return None

    def available_fields(self, table_name: str, field_map: Mapping[str, str]) -> dict[str, str]:
        """Return only (alias -> exact schema column name) pairs verified present in ``table_name``."""
        table = self.find_table(table_name)
        if table is None:
            return {}
        verified: dict[str, str] = {}
        for alias, candidate_col in field_map.items():
            col_spec = table.get_column(candidate_col)
            if col_spec is not None:
                verified[alias] = col_spec.name
        return verified

    def discover_columns(self, table_name: str, substrings: Sequence[str]) -> list[dict[str, Any]]:
        table = self.find_table(table_name)
        if table is None:
            return []
        needles = [s.lower() for s in substrings]
        found: list[dict[str, Any]] = []
        for col_name in sorted(table.columns):
            lower = col_name.lower()
            if any(needle in lower for needle in needles):
                spec = table.columns[col_name]
                found.append({
                    "column": spec.name,
                    "data_type": spec.data_type,
                    "nullable": spec.nullable,
                    "is_binary_or_packed": spec.is_binary_or_packed,
                })
        return found

    def capability_report(self) -> dict[str, Any]:
        """Generate an honest schema capability report distinguishing presence from runtime proof."""
        controller_table = self.find_table("CCitadelPlayerController")
        pawn_table = self.find_table("CCitadelPlayerPawn")
        rules_table = self.find_table("CCitadelGameRulesProxy")

        def _audit_group(table: TableSchema | None, fields: Mapping[str, str], tier: str) -> dict[str, Any]:
            out: dict[str, Any] = {}
            for alias, expected_col in fields.items():
                col_spec = table.get_column(expected_col) if table is not None else None
                out[alias] = {
                    "expected_column": expected_col,
                    "tier": tier,
                    "present_in_schema": col_spec is not None,
                    "exact_column": col_spec.name if col_spec else None,
                    "data_type": col_spec.data_type if col_spec else None,
                    "nullable": col_spec.nullable if col_spec else None,
                    "is_binary_or_packed": col_spec.is_binary_or_packed if col_spec else False,
                    "verification_status": "schema_present_runtime_unverified" if col_spec else "absent_in_schema",
                }
            return out

        def _implicit_cols(table: TableSchema | None) -> dict[str, bool]:
            if table is None:
                return {"tick": False, "entity_index": False, "delta_type": False}
            return {
                col: table.get_column(col) is not None
                for col in ("tick", "entity_index", "delta_type")
            }

        related_tables = sorted(
            name for name in self.tables
            if any(tok in name.lower() for tok in ("player", "pawn", "observer", "item", "ability", "gamerules"))
        )

        unresolved = [
            "Schema presence is NOT proof of live or historical non-null runtime values.",
            "m_vecAbilityUpgradeState__m_ItemID and __m_nUpgradeInfo wire packing and bit semantics require verification against upstream parser + completed-match probe.",
            "Not all ability upgrade entries are owned shop items; item-vs-ability filtering and sold/consumed handling require verified catalog + upgrade flags.",
            "m_hPawn may point to an observer pawn while dead; verify stable hero pawn handle or controller back-reference on real death frames.",
            "m_lifeState enum codes and m_flRespawnTime / m_flDeathTime clock basis (including pauses) require verification around observed deaths.",
            "Live SSE parity must be proven on an active broadcast, not inferred from schema 200 or ended matches.",
        ]

        return {
            "generated_at_utc": utc_now(),
            "schema_metadata": self.metadata,
            "table_count": len(self.tables),
            "key_tables": {
                "CCitadelPlayerController": {
                    "present": controller_table is not None,
                    "exact_name": controller_table.name if controller_table else None,
                    "column_count": len(controller_table.columns) if controller_table else 0,
                    "explicit_meta_columns": _implicit_cols(controller_table),
                },
                "CCitadelPlayerPawn": {
                    "present": pawn_table is not None,
                    "exact_name": pawn_table.name if pawn_table else None,
                    "column_count": len(pawn_table.columns) if pawn_table else 0,
                    "explicit_meta_columns": _implicit_cols(pawn_table),
                },
                "CCitadelGameRulesProxy": {
                    "present": rules_table is not None,
                    "exact_name": rules_table.name if rules_table else None,
                    "column_count": len(rules_table.columns) if rules_table else 0,
                    "explicit_meta_columns": _implicit_cols(rules_table),
                },
            },
            "related_tables": related_tables,
            "fields": {
                "controller_core": _audit_group(controller_table, CONTROLLER_CORE_FIELDS, "core_previously_used"),
                "controller_candidates": _audit_group(controller_table, CONTROLLER_CANDIDATE_FIELDS, "candidate_v2"),
                "pawn_candidates": _audit_group(pawn_table, PAWN_CANDIDATE_FIELDS, "candidate_v2"),
                "clock_core": _audit_group(rules_table, CLOCK_CORE_FIELDS, "core_previously_used"),
                "clock_candidates": _audit_group(rules_table, CLOCK_CANDIDATE_FIELDS, "candidate_v2"),
            },
            "discovered_columns": {
                "controller_linkage": self.discover_columns(
                    "CCitadelPlayerController", ("pawn", "hero", "handle", "slot", "owner", "connect")
                ),
                "controller_life_respawn": self.discover_columns(
                    "CCitadelPlayerController", ("respawn", "death", "life", "alive", "health")
                ),
                "controller_inventory_gold": self.discover_columns(
                    "CCitadelPlayerController", ("gold", "soul", "item", "upgrade", "inventory", "ability")
                ),
                "pawn_linkage": self.discover_columns(
                    "CCitadelPlayerPawn", ("controller", "owner", "player", "slot", "hero", "team")
                ),
                "pawn_life_respawn": self.discover_columns(
                    "CCitadelPlayerPawn", ("life", "death", "respawn", "alive", "health")
                ),
                "pawn_abilities_items": self.discover_columns(
                    "CCitadelPlayerPawn", ("ability", "item", "upgrade", "inventory")
                ),
            },
            "unresolved_facts": unresolved,
        }


def build_live_projection_sql(table: str, verified_fields: Mapping[str, str]) -> str:
    """Build a narrow live SSE SQL projection: NO joins, NO ORDER BY, NO tick-modulo WHERE."""
    safe_table = _validate_identifier(table, "table")
    if not verified_fields:
        raise SchemaContractError(f"Cannot build projection for {safe_table}: no schema-verified fields")
    projections = []
    for alias, column in verified_fields.items():
        safe_alias = _validate_identifier(alias, "alias")
        safe_col = _validate_column(column)
        projections.append(f'"{safe_col}" AS {safe_alias}')
    return f"SELECT tick, entity_index, delta_type, {', '.join(projections)} FROM {safe_table}"


def build_historical_full_sql(
    table: str,
    verified_fields: Mapping[str, str],
    *,
    max_tick: int | None = None,
    limit: int | None = None,
) -> str:
    """Build a bounded full-event historical SQL query preserving create/update/delete/leave."""
    base = build_live_projection_sql(table, verified_fields)
    if max_tick is not None:
        if isinstance(max_tick, bool) or not isinstance(max_tick, int) or max_tick < 0:
            raise ValueError("max_tick must be a non-negative integer")
        base += f" WHERE tick <= {max_tick}"
    base += " ORDER BY tick ASC, entity_index ASC"
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit must be a positive integer")
        base += f" LIMIT {limit}"
    return base


def _build_asof_cte_body(
    table: str,
    verified_fields: Mapping[str, str],
    *,
    bucket_ticks: int = 320,
    scalar_transition_aliases: Sequence[str] = (),
    list_transition_aliases: Sequence[str] = (),
    list_transition_mode: str = "cast_varchar",
    cte_name: str = "base",
) -> tuple[str, list[str], str]:
    """Return (cte_sql_fragment, outer_aliases, where_clause) preserving bucket ends + transitions."""
    if isinstance(bucket_ticks, bool) or not isinstance(bucket_ticks, int) or bucket_ticks <= 0:
        raise ValueError("bucket_ticks must be a positive integer")
    if list_transition_mode not in VALID_LIST_TRANSITION_MODES:
        raise ValueError(
            f"Unsupported list_transition_mode {list_transition_mode!r}; expected one of {sorted(VALID_LIST_TRANSITION_MODES)}"
        )
    safe_table = _validate_identifier(table, "table")
    safe_cte = _validate_identifier(cte_name, "cte")
    if not verified_fields:
        raise SchemaContractError(f"Cannot build as-of SQL for {safe_table}: no schema-verified fields")

    inner_cols: list[str] = []
    outer_aliases: list[str] = []
    lag_cols: list[str] = []
    transition_predicates: list[str] = []

    scalar_set = set(scalar_transition_aliases)
    list_set = set(list_transition_aliases)

    for alias, column in verified_fields.items():
        safe_alias = _validate_identifier(alias, "alias")
        safe_col = _validate_column(column)
        inner_cols.append(f'"{safe_col}" AS {safe_alias}')
        outer_aliases.append(safe_alias)
        if safe_alias in scalar_set:
            prev_alias = f"_v2_p_{safe_alias}"
            lag_cols.append(f'LAG("{safe_col}") OVER (PARTITION BY entity_index ORDER BY tick ASC) AS {prev_alias}')
            transition_predicates.append(f"({safe_alias} IS DISTINCT FROM {prev_alias})")
        elif safe_alias in list_set:
            if list_transition_mode == "cast_varchar":
                # Serializes full list content to catch same-length element replacements (e.g. 4->4 upgrades).
                str_alias = f"_v2_str_{safe_alias}"
                pstr_alias = f"_v2_pstr_{safe_alias}"
                lag_cols.append(f'CAST("{safe_col}" AS VARCHAR) AS {str_alias}')
                lag_cols.append(
                    f'LAG(CAST("{safe_col}" AS VARCHAR)) OVER (PARTITION BY entity_index ORDER BY tick ASC) AS {pstr_alias}'
                )
                transition_predicates.append(f"({str_alias} IS DISTINCT FROM {pstr_alias})")
            else:
                len_alias = f"_v2_len_{safe_alias}"
                plen_alias = f"_v2_plen_{safe_alias}"
                lag_cols.append(f'ARRAY_LENGTH("{safe_col}") AS {len_alias}')
                lag_cols.append(
                    f'LAG(ARRAY_LENGTH("{safe_col}")) OVER (PARTITION BY entity_index ORDER BY tick ASC) AS {plen_alias}'
                )
                transition_predicates.append(f"({len_alias} IS DISTINCT FROM {plen_alias})")

    select_parts = [
        "tick",
        "entity_index",
        "delta_type",
        *inner_cols,
        f"ROW_NUMBER() OVER (PARTITION BY entity_index, CAST(FLOOR(CAST(tick AS DOUBLE) / {bucket_ticks}) AS BIGINT) "
        "ORDER BY tick DESC) AS _v2_rn",
        *lag_cols,
    ]
    cte_sql = f"{safe_cte} AS (SELECT {', '.join(select_parts)} FROM {safe_table})"
    where_terms = ["_v2_rn = 1", "delta_type <> 'update'", *transition_predicates]
    return cte_sql, outer_aliases, " OR ".join(where_terms)


def build_historical_asof_sql(
    table: str,
    verified_fields: Mapping[str, str],
    *,
    bucket_ticks: int = 320,
    scalar_transition_aliases: Sequence[str] = (),
    list_transition_aliases: Sequence[str] = (),
    list_transition_mode: str = "cast_varchar",
) -> str:
    """Build a compact causal as-of SQL query preserving lifecycle events, bucket ends, and transitions.

    Keeps EVERY ``delta_type <> 'update'`` row (create/delete/leave), the latest row per
    ``(entity_index, bucket)``, AND every intra-bucket transition on key death/respawn/
    pawn/inventory columns so prompt transitions within a 5-second bucket are not dropped.
    """
    cte_sql, outer_aliases, where_clause = _build_asof_cte_body(
        table,
        verified_fields,
        bucket_ticks=bucket_ticks,
        scalar_transition_aliases=scalar_transition_aliases,
        list_transition_aliases=list_transition_aliases,
        list_transition_mode=list_transition_mode,
        cte_name="base",
    )
    outer_select = ", ".join(outer_aliases)
    return (
        f"WITH {cte_sql} "
        f"SELECT tick, entity_index, delta_type, {outer_select} "
        "FROM base "
        f"WHERE {where_clause} "
        "ORDER BY tick ASC, entity_index ASC"
    )


def build_historical_unified_sql(
    projections: Mapping[str, Mapping[str, Any]],
    *,
    bucket_ticks: int = 320,
    include_transitions: bool = True,
    list_transition_mode: str = "cast_varchar",
) -> str:
    """Build ONE hosted UNION ALL query per match combining controller, pawn, and clock projections.

    Reduces 3 separate hosted SQL jobs/match down to 1 job/match (cutting 500-match quota
    usage from 1,500 submissions to 500) with zero SQL joins across time. Client code splits
    rows by ``_src`` ('controller' | 'pawn' | 'clock') and reconstructs state causally.
    """
    ctrl_spec = projections.get("controller") or {}
    clock_spec = projections.get("clock") or {}
    pawn_spec = projections.get("pawn") or {}

    ctrl_table = ctrl_spec.get("table")
    ctrl_fields = dict(ctrl_spec.get("fields") or {})
    clock_table = clock_spec.get("table")
    clock_fields = dict(clock_spec.get("fields") or {})
    pawn_table = pawn_spec.get("table")
    pawn_fields = dict(pawn_spec.get("fields") or {})

    if not ctrl_table or not ctrl_fields or not clock_table or not clock_fields:
        raise SchemaContractError("Unified SQL requires verified controller and clock projections")

    # Verify strict alias disjointness across branches so UNION ALL columns never collide.
    ctrl_keys = list(ctrl_fields.keys())
    pawn_keys = list(pawn_fields.keys()) if (pawn_table and pawn_fields) else []
    clock_keys = list(clock_fields.keys())
    all_aliases = ctrl_keys + pawn_keys + clock_keys
    if len(set(all_aliases)) != len(all_aliases):
        raise SchemaContractError("Unified SQL aliases must be disjoint across controller, pawn, and clock")

    ctes: list[str] = []
    branches: list[str] = []

    ctrl_cte, _, ctrl_where = _build_asof_cte_body(
        ctrl_table,
        ctrl_fields,
        bucket_ticks=bucket_ticks,
        scalar_transition_aliases=CONTROLLER_SCALAR_TRANSITION_ALIASES if include_transitions else (),
        list_transition_aliases=CONTROLLER_LIST_TRANSITION_ALIASES if include_transitions else (),
        list_transition_mode=list_transition_mode,
        cte_name="ctrl_base",
    )
    ctes.append(ctrl_cte)
    ctrl_select = ["'controller' AS _src", "tick", "entity_index", "delta_type"] + [
        (alias if alias in ctrl_fields else f"NULL AS {alias}") for alias in all_aliases
    ]
    branches.append(f"SELECT {', '.join(ctrl_select)} FROM ctrl_base WHERE {ctrl_where}")

    if pawn_table and pawn_fields:
        pawn_cte, _, pawn_where = _build_asof_cte_body(
            pawn_table,
            pawn_fields,
            bucket_ticks=bucket_ticks,
            scalar_transition_aliases=PAWN_SCALAR_TRANSITION_ALIASES if include_transitions else (),
            list_transition_mode=list_transition_mode,
            cte_name="pawn_base",
        )
        ctes.append(pawn_cte)
        pawn_select = ["'pawn' AS _src", "tick", "entity_index", "delta_type"] + [
            (alias if alias in pawn_fields else f"NULL AS {alias}") for alias in all_aliases
        ]
        branches.append(f"SELECT {', '.join(pawn_select)} FROM pawn_base WHERE {pawn_where}")

    safe_clock_table = _validate_identifier(clock_table, "table")
    clock_select = ["'clock' AS _src", "tick", "entity_index", "delta_type"]
    for alias in all_aliases:
        if alias in clock_fields:
            safe_col = _validate_column(clock_fields[alias])
            safe_alias = _validate_identifier(alias, "alias")
            clock_select.append(f'"{safe_col}" AS {safe_alias}')
        else:
            clock_select.append(f"NULL AS {alias}")
    branches.append(f"SELECT {', '.join(clock_select)} FROM {safe_clock_table}")

    return f"WITH {', '.join(ctes)} {' UNION ALL '.join(branches)} ORDER BY tick ASC, _src ASC, entity_index ASC"


ITEM_ENTITY_REQUIRED_COLUMNS: tuple[str, ...] = (
    "m_nSubclassID",
    "m_hOwnerEntity",
    "m_eAbilitySlot",
    "m_nUpgradeInfo",
)
ITEM_ENTITY_TABLE_PREFIXES: tuple[str, ...] = (
    "CCitadel_WeaponUpgrade_",
    "CCitadel_ArmorUpgrade_",
    "CCitadel_TechUpgrade_",
    "CCitadel_UtilityUpgrade_",
    "CCitadel_Upgrade_",
    "CCitadel_Item_",
)


def discover_item_entity_tables(schema: DemoSchemaCatalog) -> list[str]:
    """Return sorted schema-verified upgrade/item entity table names exposing ownership & slot columns."""
    out: list[str] = []
    for tname, table in schema.tables.items():
        if not tname.startswith(ITEM_ENTITY_TABLE_PREFIXES):
            continue
        if all(table.get_column(col) is not None for col in ITEM_ENTITY_REQUIRED_COLUMNS):
            out.append(tname)
    return sorted(out)


def build_item_entities_union_sql(
    schema: DemoSchemaCatalog,
    *,
    max_tables: int | None = None,
    include_order_by: bool = True,
) -> str:
    """Build a single-stream UNION ALL SQL query over schema-verified shop item entity tables."""
    tables = discover_item_entity_tables(schema)
    if max_tables is not None:
        if isinstance(max_tables, bool) or max_tables <= 0:
            raise ValueError("max_tables must be a positive integer")
        tables = tables[:max_tables]
    if not tables:
        raise SchemaContractError("Demo schema contains no upgrade/item entity tables with required columns")

    branches: list[str] = []
    for tname in tables:
        safe_table = _validate_identifier(tname, "table")
        branches.append(
            f"SELECT '{safe_table}' AS _item_table, tick, entity_index, delta_type, "
            '"m_nSubclassID" AS subclass_id, "m_hOwnerEntity" AS owner_handle, '
            '"m_eAbilitySlot" AS ability_slot, "m_nUpgradeInfo" AS upgrade_info '
            f"FROM {safe_table}"
        )
    sql = " UNION ALL ".join(branches)
    if include_order_by:
        sql += " ORDER BY tick ASC, entity_index ASC"
    return sql


def build_game_event_sql(
    schema: DemoSchemaCatalog,
    table_name: str,
    *,
    columns: Sequence[str] | None = None,
    limit: int | None = None,
) -> str:
    """Build a schema-verified query for a game-event table (e.g. ItemPurchaseNotificationEvent)."""
    table = schema.find_table(table_name)
    if table is None:
        raise SchemaContractError(f"Demo schema is missing event table {table_name!r}")
    safe_table = _validate_identifier(table.name, "table")
    selected = list(columns) if columns is not None else list(table.columns.keys())
    if not selected:
        raise SchemaContractError(f"Event table {safe_table} exposes no columns")
    verified_cols: list[str] = []
    for col in selected:
        col_spec = table.get_column(col)
        if col_spec is None:
            raise SchemaContractError(f"Event table {safe_table} is missing column {col!r}")
        safe_col = _validate_column(col_spec.name)
        verified_cols.append(f'"{safe_col}"' if safe_col != "tick" else "tick")
    sql = f"SELECT {', '.join(verified_cols)} FROM {safe_table} ORDER BY tick ASC"
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit must be a positive integer")
        sql += f" LIMIT {limit}"
    return sql


class CapabilityAuditor:
    """Fetch, cache, reuse, and audit Deadlock API OpenAPI, demo schema, and same-host assets."""

    def __init__(
        self,
        http: BoundedHttpClient,
        *,
        api_base: str = DEFAULT_API_BASE,
        assets_base: str | None = None,
        audit_dir: Path | str | None = None,
    ):
        self.http = http
        self.api_base = api_base.rstrip("/")
        # Same host by default; obsolete assets.deadlock-api.com DNS is never used unless explicitly passed.
        self.assets_base = (assets_base or self.api_base).rstrip("/")
        self.audit_dir = Path(audit_dir) if audit_dir is not None else (self.http.root / "audit")

    def _try_load_local_json(self, filename: str) -> Any | None:
        candidate = self.audit_dir / filename
        if not candidate.exists():
            return None
        try:
            return json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def fetch_openapi(
        self,
        *,
        refresh: bool = False,
        reuse_coordinator_files: bool = True,
    ) -> OpenApiWireAdapter:
        url = self.api_base + PATH_OPENAPI
        if not refresh and reuse_coordinator_files and self.api_base == DEFAULT_API_BASE:
            local_spec = self._try_load_local_json("coordinator-openapi.json")
            if isinstance(local_spec, Mapping) and "paths" in local_spec:
                return OpenApiWireAdapter(local_spec, source_url=url)
        cache_key = None if refresh else DiskCache.make_key("openapi", url)
        result = self.http.request_bytes(
            "GET",
            url,
            category="schema_audit",
            cache_key=cache_key,
            max_response_bytes=15_000_000,
        )
        spec = result.json()
        return OpenApiWireAdapter(spec, source_url=url)

    def fetch_demo_schema(
        self,
        adapter: OpenApiWireAdapter,
        *,
        match_id: int | None = None,
        broadcast_url: str | None = None,
        refresh: bool = False,
        reuse_coordinator_files: bool = True,
    ) -> tuple[DemoSchemaCatalog, dict[str, Any]]:
        params = adapter.build_demo_schema_params(match_id=match_id, broadcast_url=broadcast_url)
        url = self.api_base + PATH_DEMO_SCHEMA
        if not refresh and reuse_coordinator_files and not params and self.api_base == DEFAULT_API_BASE:
            local_schema = self._try_load_local_json("coordinator-schema.json")
            if local_schema is not None:
                catalog = DemoSchemaCatalog.from_payload(local_schema)
                return catalog, {
                    "url": url,
                    "params": params,
                    "from_cache": True,
                    "reused_local_file": str(self.audit_dir / "coordinator-schema.json"),
                    "bytes_charged": 0,
                    "on_disk_bytes": (self.audit_dir / "coordinator-schema.json").stat().st_size,
                }
        cache_id = f"{url}:{json.dumps(params, sort_keys=True)}"
        cache_key = None if refresh else DiskCache.make_key("demo_schema", cache_id)
        result = self.http.request_bytes(
            "GET",
            url,
            category="schema_audit",
            params=params or None,
            cache_key=cache_key,
            max_response_bytes=20_000_000,
        )
        raw_payload = result.json()
        catalog = DemoSchemaCatalog.from_payload(raw_payload)
        meta = {
            "url": result.url,
            "params": params,
            "from_cache": result.from_cache,
            "bytes_charged": result.bytes_charged,
            "on_disk_bytes": result.on_disk_bytes,
        }
        return catalog, meta

    def fetch_assets_item_catalog(
        self,
        *,
        adapter: OpenApiWireAdapter | None = None,
        client_version: int | None = None,
        language: str = "english",
        refresh: bool = False,
    ) -> tuple[ItemCatalog, dict[str, Any]]:
        """Fetch official items, heroes, and client-versions from the SAME API OpenAPI spec."""
        same_host = self.assets_base == self.api_base
        openapi_bytes = 0
        openapi_from_cache = True
        if adapter is not None and same_host:
            assets_adapter = adapter
            openapi_url = adapter.source_url
        else:
            openapi_url = self.assets_base + PATH_OPENAPI
            openapi_key = None if refresh else DiskCache.make_key("assets_openapi", openapi_url)
            openapi_res = self.http.request_bytes(
                "GET",
                openapi_url,
                category="catalog",
                include_api_key=same_host,
                cache_key=openapi_key,
                max_response_bytes=10_000_000,
            )
            openapi_bytes = openapi_res.bytes_charged
            openapi_from_cache = openapi_res.from_cache
            assets_adapter = OpenApiWireAdapter(openapi_res.json(), source_url=openapi_url)

        paths = assets_adapter.resolve_assets_catalog_paths()
        items_path = paths.get("items_path")
        if not items_path:
            raise SchemaContractError(
                f"OpenAPI spec at {openapi_url} did not document /v1/assets/items, /v2/items, or /v1/items"
            )

        items_params: dict[str, Any] = {}
        items_op = assets_adapter.inspect_operation(items_path, "get")
        if "language" in (items_op.get("query_params") or {}) and language:
            items_params["language"] = language
        if "client_version" in (items_op.get("query_params") or {}) and client_version is not None:
            items_params["client_version"] = int(client_version)

        items_url = self.assets_base + items_path
        items_cache_id = f"{items_url}:{json.dumps(items_params, sort_keys=True)}"
        items_key = None if refresh else DiskCache.make_key("assets_items", items_cache_id)
        items_res = self.http.request_bytes(
            "GET",
            items_url,
            category="catalog",
            params=items_params or None,
            include_api_key=same_host,
            cache_key=items_key,
            max_response_bytes=25_000_000,
        )
        records = items_res.json()
        if not isinstance(records, list):
            raise SchemaContractError(f"Expected list from {items_url}, got {type(records).__name__}")
        catalog = ItemCatalog.from_assets_items_json(
            records,
            source=items_url,
            client_version=client_version,
        )

        total_bytes = openapi_bytes + items_res.bytes_charged
        all_cached = openapi_from_cache and items_res.from_cache
        client_versions_latest: int | None = None
        client_versions_count: int | None = None
        cv_path = paths.get("client_versions_path")
        if cv_path:
            cv_url = self.assets_base + cv_path
            cv_key = None if refresh else DiskCache.make_key("assets_client_versions", cv_url)
            cv_res = self.http.request_bytes(
                "GET",
                cv_url,
                category="catalog",
                include_api_key=same_host,
                cache_key=cv_key,
                max_response_bytes=2_000_000,
            )
            total_bytes += cv_res.bytes_charged
            all_cached = all_cached and cv_res.from_cache
            cv_data = cv_res.json()
            if isinstance(cv_data, list):
                client_versions_count = len(cv_data)
                int_versions = [v for v in cv_data if type(v) is int]
                if int_versions:
                    client_versions_latest = max(int_versions)

        heroes_count: int | None = None
        heroes_path = paths.get("heroes_path")
        if heroes_path:
            h_params: dict[str, Any] = {}
            h_op = assets_adapter.inspect_operation(heroes_path, "get")
            if "language" in (h_op.get("query_params") or {}) and language:
                h_params["language"] = language
            if "client_version" in (h_op.get("query_params") or {}) and client_version is not None:
                h_params["client_version"] = int(client_version)
            h_url = self.assets_base + heroes_path
            h_key = None if refresh else DiskCache.make_key("assets_heroes", f"{h_url}:{json.dumps(h_params, sort_keys=True)}")
            h_res = self.http.request_bytes(
                "GET",
                h_url,
                category="catalog",
                params=h_params or None,
                include_api_key=same_host,
                cache_key=h_key,
                max_response_bytes=15_000_000,
            )
            total_bytes += h_res.bytes_charged
            all_cached = all_cached and h_res.from_cache
            h_data = h_res.json()
            if isinstance(h_data, list):
                heroes_count = len(h_data)
                compact_heroes = {
                    str(h["id"]): {
                        "id": h["id"],
                        "name": h.get("name"),
                        "class_name": h.get("class_name"),
                    }
                    for h in h_data
                    if isinstance(h, Mapping) and type(h.get("id")) is int
                }
                atomic_write_json(self.audit_dir / "heroes_catalog.json", compact_heroes)

        atomic_write_json(self.audit_dir / "item_catalog.json", catalog.to_dict())

        by_type: dict[str, int] = {}
        for item in catalog._items.values():
            key = item.item_type or "unknown"
            by_type[key] = by_type.get(key, 0) + 1

        summary = {
            "assets_openapi_url": openapi_url,
            "same_host_as_api": same_host,
            "items_url": items_url,
            "items_params": items_params,
            "heroes_path_discovered": heroes_path,
            "heroes_count": heroes_count,
            "client_versions_path_discovered": cv_path,
            "client_versions_count": client_versions_count,
            "latest_client_version": client_versions_latest,
            "patches_path_discovered": paths.get("patches_path"),
            "total_records": len(records),
            "catalog_entries": len(catalog),
            "counts_by_type": by_type,
            "shop_items": sum(1 for item in catalog._items.values() if item.is_shop_item),
            "non_shop_entries": sum(1 for item in catalog._items.values() if not item.is_shop_item),
            "item_catalog_file": str(self.audit_dir / "item_catalog.json"),
            "bytes_charged": total_bytes,
            "from_cache": all_cached,
        }
        return catalog, summary

    def run_audit(
        self,
        *,
        match_id: int | None = None,
        include_assets: bool = False,
        client_version: int | None = None,
        refresh: bool = False,
        reuse_coordinator_files: bool = True,
    ) -> dict[str, Any]:
        """Run full OpenAPI + demo schema + optional same-host assets audit under live-v2/audit."""
        self.audit_dir.mkdir(parents=True, exist_ok=True)
        adapter = self.fetch_openapi(refresh=refresh, reuse_coordinator_files=reuse_coordinator_files)
        openapi_summary = adapter.summarize_target_endpoints()
        atomic_write_json(self.audit_dir / "openapi_summary.json", openapi_summary)

        schema_catalog, schema_fetch_meta = self.fetch_demo_schema(
            adapter,
            match_id=match_id,
            refresh=refresh,
            reuse_coordinator_files=reuse_coordinator_files,
        )
        schema_report = schema_catalog.capability_report()
        schema_report["fetch"] = schema_fetch_meta
        if match_id is not None:
            schema_report["requested_match_id"] = int(match_id)

        report_name = f"demo_schema_report_match_{match_id}.json" if match_id is not None else "demo_schema_report.json"
        atomic_write_json(self.audit_dir / report_name, schema_report)

        assets_summary: dict[str, Any] | None = None
        if include_assets:
            _item_catalog, assets_summary = self.fetch_assets_item_catalog(
                adapter=adapter,
                client_version=client_version,
                refresh=refresh,
            )
            atomic_write_json(self.audit_dir / "item_catalog_summary.json", assets_summary)

        receipt = {
            "generated_at_utc": utc_now(),
            "openapi_summary_file": str(self.audit_dir / "openapi_summary.json"),
            "demo_schema_report_file": str(self.audit_dir / report_name),
            "api_version": openapi_summary.get("api_version"),
            "requested_match_id": match_id,
            "schema_metadata": schema_report.get("schema_metadata"),
            "key_tables": schema_report.get("key_tables"),
            "assets_catalog": assets_summary,
            "budget": self.http.ledger.summary(),
        }
        self._write_markdown_receipt(openapi_summary, schema_report, assets_summary)
        return receipt

    def _write_markdown_receipt(
        self,
        openapi_summary: Mapping[str, Any],
        schema_report: Mapping[str, Any],
        assets_summary: Mapping[str, Any] | None,
    ) -> None:
        lines = [
            "# Live v2 Capability Audit Receipt",
            "",
            f"- Generated UTC: `{schema_report.get('generated_at_utc')}`",
            f"- API Version: `{openapi_summary.get('api_version')}`",
            f"- Schema Metadata: `{json.dumps(schema_report.get('schema_metadata') or {}, sort_keys=True)}`",
            f"- Tables in Demo Schema: `{schema_report.get('table_count')}`",
            "",
            "## Documented Target Endpoints",
            "",
            "| Endpoint | Present | Query Params | Body Fields |",
            "|---|---|---|---|",
        ]
        for ep_key, ep in (openapi_summary.get("endpoints") or {}).items():
            qparams = ", ".join(sorted((ep.get("query_params") or {}).keys())) or "-"
            rb = ep.get("request_body") or {}
            js = rb.get("json_schema") or {}
            bprops = ", ".join(sorted((js.get("properties") or {}).keys())) or "-"
            lines.append(f"| `{ep_key}` | `{ep.get('exists')}` | `{qparams}` | `{bprops}` |")

        lines.extend([
            "",
            "## Candidate Field Presence (Schema Only — Runtime Unverified)",
            "",
            "| Group | Alias | Expected Column | Present | Arrow Type | Binary/Packed |",
            "|---|---|---|---|---|---|",
        ])
        for group_name, fields in (schema_report.get("fields") or {}).items():
            for alias, info in fields.items():
                lines.append(
                    f"| `{group_name}` | `{alias}` | `{info['expected_column']}` | "
                    f"`{info['present_in_schema']}` | `{info['data_type']}` | `{info['is_binary_or_packed']}` |"
                )

        if assets_summary:
            lines.extend([
                "",
                "## Assets Item Catalog Summary",
                "",
                f"- Source: `{assets_summary.get('items_url')}`",
                f"- Entries: `{assets_summary.get('catalog_entries')}` "
                f"(shop items: `{assets_summary.get('shop_items')}`, non-shop: `{assets_summary.get('non_shop_entries')}`)",
            ])

        lines.extend(["", "## Unresolved Facts Pending Probe", ""])
        for item in schema_report.get("unresolved_facts") or []:
            lines.append(f"- {item}")

        text = "\n".join(lines) + "\n"
        atomic_write_bytes(self.audit_dir / "CAPABILITY_AUDIT_RECEIPT.md", text.encode("utf-8"))
