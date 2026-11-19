"""Nullable scalar, Arrow Binary, entity-handle, inventory, and life-state decoding.

Design invariants:
- Unknown/missing values stay ``None``; never fabricate ``0``, ``True`` (alive),
  empty inventory ``[]``, or numbered item slots.
- Binary/packed inventory arrays (e.g. ``m_vecAbilityUpgradeState__m_ItemID`` and
  ``m_vecAbilityUpgradeState__m_nUpgradeInfo``) are only semantically interpreted
  when an explicit verified ``UpgradeInfoSpec`` and ``ItemCatalog`` are supplied.
- Life-state enum values and respawn timestamp clock bases are only interpreted
  when an explicit verified ``TimingSemanticsSpec`` is supplied.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

SOURCE2_DEFAULT_INDEX_MASK = 0x3FFF
SOURCE2_INDEX_BITS = 14
SOURCE2_INVALID_HANDLES = frozenset({0xFFFFFFFF, 0x00FFFFFF, 0})

TIME_ORIGIN_MATCH_RELATIVE = "match_relative"
TIME_ORIGIN_SERVER_ABSOLUTE = "server_absolute"
VALID_TIME_ORIGINS = frozenset({TIME_ORIGIN_MATCH_RELATIVE, TIME_ORIGIN_SERVER_ABSOLUTE})


class DecodeError(ValueError):
    """Raised when a wire value violates expected formatting."""


class BinaryDecodeError(DecodeError):
    """Raised when an Arrow Binary / hex / packed value cannot be decoded safely."""


def parse_optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return int(value)
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text, 10)
        except ValueError:
            return None
    return None


def parse_optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        result = float(value)
        return result if math.isfinite(result) else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            result = float(text)
            return result if math.isfinite(result) else None
        except ValueError:
            return None
    return None


def parse_optional_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lower = value.strip().lower()
        if lower in ("true", "1"):
            return True
        if lower in ("false", "0"):
            return False
    return None


def decode_arrow_binary(value: Any) -> tuple[bytes, str] | None:
    """Decode hosted Arrow Binary JSON representations into raw bytes + wire encoding."""
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray)):
        return bytes(value), "bytes"
    if isinstance(value, str):
        text = value.strip()
        if text.startswith(("0x", "0X")):
            text = text[2:]
        if text == "":
            return b"", "hex"
        if len(text) % 2 != 0:
            raise BinaryDecodeError(f"Odd-length hex string ({len(text)} chars) cannot decode to bytes")
        try:
            return bytes.fromhex(text), "hex"
        except ValueError as error:
            raise BinaryDecodeError("Invalid hex string in binary field") from error
    if isinstance(value, (list, tuple)):
        if all(type(item) is int and 0 <= item <= 255 for item in value):
            return bytes(value), "byte_list"
        raise BinaryDecodeError("List binary payload contains non-byte entries")
    raise BinaryDecodeError(f"Unsupported binary representation: {type(value).__name__}")


def decode_le_uint(
    value: Any,
    *,
    allowed_byte_lengths: Sequence[int] = (1, 2, 4, 8),
) -> int | None:
    """Decode a nullable unsigned integer or Arrow Binary little-endian scalar."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise BinaryDecodeError("Boolean cannot be decoded as unsigned integer")
    if isinstance(value, int):
        if value < 0:
            raise BinaryDecodeError(f"Expected non-negative integer, got {value}")
        return int(value)
    decoded = decode_arrow_binary(value)
    assert decoded is not None
    raw, _encoding = decoded
    if len(raw) == 0:
        raise BinaryDecodeError("Empty binary payload cannot be decoded as an integer")
    if len(raw) not in allowed_byte_lengths:
        raise BinaryDecodeError(
            f"Unexpected binary integer width {len(raw)} bytes (allowed: {tuple(allowed_byte_lengths)})"
        )
    return int.from_bytes(raw, "little", signed=False)


def decode_lobby_slot(value: Any) -> int | None:
    """Decode ``m_unLobbyPlayerSlot`` matching proven little-endian Arrow Binary semantics."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise BinaryDecodeError("Boolean is not a valid lobby slot")
    if isinstance(value, int):
        if value < 0:
            raise BinaryDecodeError("Lobby slot cannot be negative")
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            raw, _ = decode_arrow_binary(text)
            if len(raw) in (1, 2, 4, 8):
                return int.from_bytes(raw, "little", signed=False)
        except BinaryDecodeError:
            pass
        try:
            parsed = int(text, 10)
            if parsed >= 0:
                return parsed
        except ValueError as error:
            raise BinaryDecodeError(f"Invalid lobby slot value: {text!r}") from error
    if isinstance(value, (bytes, bytearray, list, tuple)):
        return decode_le_uint(value, allowed_byte_lengths=(1, 2, 4, 8))
    raise BinaryDecodeError(f"Unsupported lobby slot type: {type(value).__name__}")


def decode_game_state(value: Any) -> int | None:
    """Decode ``m_pGameRules__m_eGameState`` (nullable int or little-endian Arrow Binary)."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise BinaryDecodeError("Boolean is not a valid game_state")
    if isinstance(value, int):
        return int(value) if value >= 0 else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return decode_le_uint(text, allowed_byte_lengths=(1, 2, 4, 8))
        except BinaryDecodeError:
            parsed = parse_optional_int(text)
            if parsed is not None and parsed >= 0:
                return parsed
            raise
    return decode_le_uint(value, allowed_byte_lengths=(1, 2, 4, 8))


def decode_connected_state(value: Any) -> int | None:
    """Decode ``CCitadelPlayerController.m_iConnected`` (0 = connected, non-zero = disconnected/etc.)."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise BinaryDecodeError("Boolean is not a valid connected_state")
    if isinstance(value, int):
        return int(value) if value >= 0 else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return decode_le_uint(text, allowed_byte_lengths=(1, 2, 4, 8))
        except BinaryDecodeError:
            parsed = parse_optional_int(text)
            if parsed is not None and parsed >= 0:
                return parsed
            raise
    return decode_le_uint(value, allowed_byte_lengths=(1, 2, 4, 8))


@dataclass(frozen=True)
class DecodedArray:
    values: tuple[int | None, ...] | None
    raw_bytes: bytes | None
    wire_format: str
    element_width: int | None
    length: int | None
    errors: tuple[str, ...] = ()

    @property
    def is_null(self) -> bool:
        return self.wire_format == "null"

    @property
    def is_decoded(self) -> bool:
        return self.values is not None and not self.errors


def decode_uint_array(
    value: Any,
    *,
    element_width: int | None = None,
    schema_is_binary_blob: bool = False,
) -> DecodedArray:
    """Decode a nullable list or packed binary blob of unsigned integers without guessing width."""
    if value is None:
        return DecodedArray(
            values=None,
            raw_bytes=None,
            wire_format="null",
            element_width=element_width,
            length=None,
        )

    if isinstance(value, (list, tuple)) and not schema_is_binary_blob:
        if len(value) == 0:
            return DecodedArray(
                values=(),
                raw_bytes=None,
                wire_format="list_empty",
                element_width=element_width,
                length=0,
            )
        out: list[int | None] = []
        errors: list[str] = []
        elem_formats: set[str] = set()
        for idx, item in enumerate(value):
            if item is None:
                out.append(None)
                elem_formats.add("null")
                continue
            if isinstance(item, bool):
                errors.append(f"Element {idx} is bool, not uint")
                continue
            if isinstance(item, int):
                if item < 0:
                    errors.append(f"Element {idx} is negative int ({item})")
                else:
                    out.append(int(item))
                    elem_formats.add("int")
                continue
            try:
                allowed = (element_width,) if element_width is not None else (1, 2, 4, 8)
                decoded_val = decode_le_uint(item, allowed_byte_lengths=allowed)
                out.append(decoded_val)
                elem_formats.add("binary_scalar")
            except BinaryDecodeError as error:
                errors.append(f"Element {idx}: {error}")
        wire_fmt = "list_" + "_".join(sorted(elem_formats)) if elem_formats else "list_invalid"
        if errors:
            return DecodedArray(
                values=None,
                raw_bytes=None,
                wire_format=wire_fmt,
                element_width=element_width,
                length=len(value),
                errors=tuple(errors),
            )
        return DecodedArray(
            values=tuple(out),
            raw_bytes=None,
            wire_format=wire_fmt,
            element_width=element_width,
            length=len(out),
        )

    # Single packed binary blob (hex string, bytes, or byte list when schema_is_binary_blob=True).
    try:
        decoded = decode_arrow_binary(value)
    except BinaryDecodeError as error:
        return DecodedArray(
            values=None,
            raw_bytes=None,
            wire_format="unrecognized_binary",
            element_width=element_width,
            length=None,
            errors=(str(error),),
        )
    assert decoded is not None
    raw, encoding = decoded
    if len(raw) == 0:
        return DecodedArray(
            values=(),
            raw_bytes=b"",
            wire_format=f"{encoding}_empty",
            element_width=element_width,
            length=0,
        )
    if element_width is None:
        return DecodedArray(
            values=None,
            raw_bytes=raw,
            wire_format=f"{encoding}_blob_untyped",
            element_width=None,
            length=len(raw),
            errors=("element_width not verified; raw bytes preserved without guessing packing",),
        )
    if element_width <= 0 or len(raw) % element_width != 0:
        return DecodedArray(
            values=None,
            raw_bytes=raw,
            wire_format=f"{encoding}_blob_misaligned",
            element_width=element_width,
            length=len(raw),
            errors=(f"Binary length {len(raw)} is not divisible by element_width={element_width}",),
        )
    words = tuple(
        int.from_bytes(raw[offset:offset + element_width], "little", signed=False)
        for offset in range(0, len(raw), element_width)
    )
    return DecodedArray(
        values=words,
        raw_bytes=raw,
        wire_format=f"{encoding}_le_uint{element_width * 8}",
        element_width=element_width,
        length=len(words),
    )


def inspect_binary_array_samples(samples: Sequence[Any], *, max_preview: int = 5) -> dict[str, Any]:
    """Summarize raw array/binary observations for empirical audit without asserting semantics."""
    non_null = [s for s in samples if s is not None]
    python_types = sorted({type(s).__name__ for s in non_null})
    byte_lengths: set[int] = set()
    list_lengths: set[int] = set()
    divisible_by = {2: True, 4: True, 8: True}
    raw_blob_count = 0
    previews: list[dict[str, Any]] = []

    for sample in non_null:
        if isinstance(sample, (list, tuple)):
            list_lengths.add(len(sample))
            if len(previews) < max_preview:
                entry_list: dict[str, Any] = {
                    "kind": "list",
                    "length": len(sample),
                    "head": list(sample[:8]),
                }
                if sample and all(isinstance(x, str) and len(x) == 16 for x in sample[:8]):
                    try:
                        entry_list["exploratory_le64_head"] = [
                            int.from_bytes(bytes.fromhex(x), "little", signed=False)
                            for x in sample[:8]
                        ]
                    except ValueError:
                        pass
                previews.append(entry_list)
            if sample and all(type(x) is int and 0 <= x <= 255 for x in sample):
                byte_lengths.add(len(sample))
        elif isinstance(sample, (str, bytes, bytearray)):
            try:
                decoded = decode_arrow_binary(sample)
                if decoded is not None:
                    raw, enc = decoded
                    raw_blob_count += 1
                    byte_lengths.add(len(raw))
                    for width in (2, 4, 8):
                        if len(raw) % width != 0:
                            divisible_by[width] = False
                    if len(previews) < max_preview:
                        entry: dict[str, Any] = {
                            "kind": f"binary_{enc}",
                            "byte_length": len(raw),
                            "hex_prefix": raw[:32].hex(),
                        }
                        if len(raw) > 0 and len(raw) % 4 == 0:
                            entry["exploratory_u32_le_head"] = [
                                int.from_bytes(raw[i:i + 4], "little", signed=False)
                                for i in range(0, min(len(raw), 32), 4)
                            ]
                        previews.append(entry)
            except BinaryDecodeError:
                if len(previews) < max_preview:
                    previews.append({"kind": "non_hex_string", "prefix": str(sample)[:64]})

    return {
        "total_samples": len(samples),
        "non_null_samples": len(non_null),
        "null_samples": len(samples) - len(non_null),
        "python_types_observed": python_types,
        "list_lengths_observed": sorted(list_lengths)[:20],
        "byte_lengths_observed": sorted(byte_lengths)[:20],
        "binary_divisible_by": divisible_by if raw_blob_count > 0 else None,
        "previews_exploratory_only": previews,
    }


@dataclass(frozen=True)
class EntityHandle:
    raw: int
    entity_index: int | None
    serial: int | None
    is_valid: bool
    index_mask: int = SOURCE2_DEFAULT_INDEX_MASK


def decode_entity_handle(
    value: Any,
    *,
    index_mask: int = SOURCE2_DEFAULT_INDEX_MASK,
    index_bits: int = SOURCE2_INDEX_BITS,
) -> EntityHandle | None:
    """Decode a Source 2 32-bit CHandle (nullable int or 4-byte little-endian Arrow Binary)."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise BinaryDecodeError("Boolean is not an entity handle")
    if isinstance(value, int):
        raw_u32 = value & 0xFFFFFFFF
    else:
        raw_u32 = decode_le_uint(value, allowed_byte_lengths=(4, 8))
        assert raw_u32 is not None
        raw_u32 &= 0xFFFFFFFF
    entity_index = raw_u32 & index_mask
    serial = raw_u32 >> index_bits
    is_valid = (
        raw_u32 not in SOURCE2_INVALID_HANDLES
        and entity_index != index_mask
        and entity_index != 0
    )
    return EntityHandle(
        raw=raw_u32,
        entity_index=entity_index if is_valid else None,
        serial=serial if is_valid else None,
        is_valid=is_valid,
        index_mask=index_mask,
    )


@dataclass(frozen=True)
class PawnLinkageResult:
    pawn_entity_index: int | None
    pawn_row: dict[str, Any] | None
    strategy: str
    is_observer_suspect: bool = False
    handle_serial: int | None = None
    warning: str | None = None


class HeroPawnResolver:
    """Resolve a player controller to its hero pawn without accepting observer pawns."""

    def __init__(self, *, index_mask: int = SOURCE2_DEFAULT_INDEX_MASK, index_bits: int = SOURCE2_INDEX_BITS):
        self.index_mask = int(index_mask)
        self.index_bits = int(index_bits)
        # Map controller_entity_index -> last verified (pawn_entity_index, pawn_serial_or_none)
        self._sticky_hero_pawns: dict[int, tuple[int, int | None]] = {}

    def reset(self) -> None:
        self._sticky_hero_pawns.clear()

    def _safe_handle(self, raw_value: Any) -> EntityHandle | None:
        if raw_value is None:
            return None
        try:
            return decode_entity_handle(raw_value, index_mask=self.index_mask, index_bits=self.index_bits)
        except BinaryDecodeError:
            return None

    def _pawn_matches_controller(
        self,
        controller_index: int,
        controller_row: Mapping[str, Any],
        pawn_row: Mapping[str, Any],
    ) -> bool:
        # Check optional back-references if present; never assume equality on missing fields.
        for ctrl_field in ("pawn_controller_handle", "pawn_default_controller_handle", "pawn_original_controller_handle"):
            if ctrl_field in pawn_row and pawn_row[ctrl_field] is not None:
                handle = self._safe_handle(pawn_row[ctrl_field])
                if handle is not None and handle.is_valid and handle.entity_index != controller_index:
                    return False
        ctrl_team = parse_optional_int(controller_row.get("team"))
        pawn_team = parse_optional_int(pawn_row.get("pawn_team"))
        if ctrl_team is not None and pawn_team is not None and ctrl_team != pawn_team:
            return False
        return True

    def resolve(
        self,
        controller_index: int,
        controller_row: Mapping[str, Any],
        hero_pawns: Mapping[int, Mapping[str, Any]],
    ) -> PawnLinkageResult:
        # 1. Explicit hero-pawn handle (if exposed by schema, e.g. m_hHeroPawn / m_hAssignedHero).
        raw_pawn_handle = self._safe_handle(controller_row.get("pawn_handle"))
        pawn_points_outside_hero_table = bool(
            raw_pawn_handle is not None
            and raw_pawn_handle.is_valid
            and raw_pawn_handle.entity_index not in hero_pawns
        )
        for field_name in ("hero_pawn_handle", "assigned_hero_handle"):
            handle = self._safe_handle(controller_row.get(field_name))
            if handle is not None and handle.is_valid and handle.entity_index in hero_pawns:
                pawn_row = hero_pawns[handle.entity_index]
                if self._pawn_matches_controller(controller_index, controller_row, pawn_row):
                    self._sticky_hero_pawns[controller_index] = (handle.entity_index, handle.serial)
                    return PawnLinkageResult(
                        pawn_entity_index=handle.entity_index,
                        pawn_row=dict(pawn_row),
                        strategy=field_name,
                        is_observer_suspect=pawn_points_outside_hero_table,
                        handle_serial=handle.serial,
                    )

        # 2. Reverse lookup from hero pawn back-reference handle (m_hController / m_hDefaultController / m_hOriginalController).
        reverse_matches: list[tuple[int, Mapping[str, Any]]] = []
        for pawn_idx, pawn_row in hero_pawns.items():
            matched_backref = False
            for ctrl_field in ("pawn_controller_handle", "pawn_default_controller_handle", "pawn_original_controller_handle"):
                backref = self._safe_handle(pawn_row.get(ctrl_field))
                if backref is not None and backref.is_valid and backref.entity_index == controller_index:
                    matched_backref = True
                    break
            if matched_backref and self._pawn_matches_controller(controller_index, controller_row, pawn_row):
                reverse_matches.append((pawn_idx, pawn_row))
        if len(reverse_matches) == 1:
            pawn_idx, pawn_row = reverse_matches[0]
            self._sticky_hero_pawns[controller_index] = (pawn_idx, None)
            return PawnLinkageResult(
                pawn_entity_index=pawn_idx,
                pawn_row=dict(pawn_row),
                strategy="pawn_controller_backref",
            )
        if len(reverse_matches) > 1:
            return PawnLinkageResult(
                pawn_entity_index=None,
                pawn_row=None,
                strategy="ambiguous_backref",
                warning=f"Multiple hero pawns ({[p[0] for p in reverse_matches]}) reference controller {controller_index}",
            )

        # 3. Direct m_hPawn ONLY if it resolves to an active CCitadelPlayerPawn (not an observer pawn).
        pawn_handle = self._safe_handle(controller_row.get("pawn_handle"))
        observer_suspect = False
        if pawn_handle is not None and pawn_handle.is_valid:
            if pawn_handle.entity_index in hero_pawns:
                pawn_row = hero_pawns[pawn_handle.entity_index]
                if self._pawn_matches_controller(controller_index, controller_row, pawn_row):
                    self._sticky_hero_pawns[controller_index] = (pawn_handle.entity_index, pawn_handle.serial)
                    return PawnLinkageResult(
                        pawn_entity_index=pawn_handle.entity_index,
                        pawn_row=dict(pawn_row),
                        strategy="m_hPawn_verified_hero_table",
                        handle_serial=pawn_handle.serial,
                    )
            else:
                observer_suspect = True

        # 4. If m_hPawn points elsewhere (e.g. observer pawn while dead), reuse sticky hero pawn
        # ONLY if that exact hero pawn entity still exists and still matches this controller.
        sticky = self._sticky_hero_pawns.get(controller_index)
        if sticky is not None:
            sticky_idx, sticky_serial = sticky
            if sticky_idx in hero_pawns and self._pawn_matches_controller(controller_index, controller_row, hero_pawns[sticky_idx]):
                return PawnLinkageResult(
                    pawn_entity_index=sticky_idx,
                    pawn_row=dict(hero_pawns[sticky_idx]),
                    strategy="sticky_hero_pawn_during_observer_swap" if observer_suspect else "sticky_hero_pawn",
                    is_observer_suspect=observer_suspect,
                    handle_serial=sticky_serial,
                    warning="Controller m_hPawn does not point to a hero pawn; retained verified hero pawn entity"
                    if observer_suspect
                    else None,
                )
            # Hero pawn entity no longer exists or no longer matches controller — drop sticky link.
            self._sticky_hero_pawns.pop(controller_index, None)

        return PawnLinkageResult(
            pawn_entity_index=None,
            pawn_row=None,
            strategy="unlinked_observer_pawn" if observer_suspect else "unlinked",
            is_observer_suspect=observer_suspect,
            warning="Controller m_hPawn points outside CCitadelPlayerPawn (possible observer pawn)"
            if observer_suspect
            else None,
        )


@dataclass(frozen=True)
class ItemDefinition:
    item_id: int
    name: str
    is_shop_item: bool
    cost: int | None = None
    tier: int | None = None
    category: str | None = None
    item_type: str | None = None
    class_name: str | None = None
    component_items: tuple[str, ...] = ()
    disabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "name": self.name,
            "is_shop_item": self.is_shop_item,
            "cost": self.cost,
            "tier": self.tier,
            "category": self.category,
            "item_type": self.item_type,
            "class_name": self.class_name,
            "component_items": list(self.component_items),
            "disabled": self.disabled,
        }


class ItemCatalog:
    """Lookup table distinguishing shop items from non-item hero abilities and weapons."""

    def __init__(
        self,
        items: Mapping[int, ItemDefinition],
        *,
        source: str = "unverified",
        verified: bool = False,
        client_version: int | None = None,
    ):
        self._items = {int(k): v for k, v in items.items()}
        self.source = str(source)
        self.verified = bool(verified)
        self.client_version = client_version

    def get(self, item_id: int) -> ItemDefinition | None:
        return self._items.get(int(item_id))

    def __len__(self) -> int:
        return len(self._items)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "verified": self.verified,
            "client_version": self.client_version,
            "items": {str(k): v.to_dict() for k, v in sorted(self._items.items())},
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ItemCatalog":
        raw_items = payload.get("items") or {}
        parsed: dict[int, ItemDefinition] = {}
        if isinstance(raw_items, Mapping):
            for key, rec in raw_items.items():
                if not isinstance(rec, Mapping):
                    continue
                item_id = parse_optional_int(rec.get("item_id", key))
                if item_id is None:
                    continue
                parsed[item_id] = ItemDefinition(
                    item_id=item_id,
                    name=str(rec.get("name") or f"item_{item_id}"),
                    is_shop_item=bool(rec.get("is_shop_item", False)),
                    cost=parse_optional_int(rec.get("cost")),
                    tier=parse_optional_int(rec.get("tier")),
                    category=str(rec["category"]) if rec.get("category") is not None else None,
                    item_type=str(rec["item_type"]) if rec.get("item_type") is not None else None,
                    class_name=str(rec["class_name"]) if rec.get("class_name") is not None else None,
                    component_items=tuple(str(c) for c in (rec.get("component_items") or [])),
                    disabled=bool(rec.get("disabled", False)),
                )
        return cls(
            parsed,
            source=str(payload.get("source") or "persisted"),
            verified=bool(payload.get("verified", False)) and bool(parsed),
            client_version=parse_optional_int(payload.get("client_version")),
        )

    @classmethod
    def from_assets_items_json(
        cls,
        records: Sequence[Mapping[str, Any]],
        *,
        source: str,
        client_version: int | None = None,
    ) -> "ItemCatalog":
        """Build an ItemCatalog from official ``/v1/assets/items`` item union records."""
        parsed: dict[int, ItemDefinition] = {}
        for rec in records:
            if not isinstance(rec, Mapping):
                continue
            item_id = parse_optional_int(rec.get("id"))
            if item_id is None:
                continue
            item_type = str(rec.get("type") or "").lower() or None
            shopable = parse_optional_bool(rec.get("shopable"))
            disabled = bool(parse_optional_bool(rec.get("disabled")))
            # Official API Item union distinguishes 'upgrade' (shop items) from 'ability' and 'weapon'.
            is_shop_item = (item_type == "upgrade") and (shopable is not False) and (not disabled)
            cost = parse_optional_int(rec.get("cost"))
            tier = parse_optional_int(rec.get("item_tier") if "item_tier" in rec else rec.get("tier"))
            category = str(rec.get("item_slot_type") or rec.get("slot_type") or "") or None
            class_name = str(rec.get("class_name") or "") or None
            name = str(rec.get("name") or class_name or f"item_{item_id}")
            raw_components = rec.get("component_items") or []
            components = tuple(str(c) for c in raw_components) if isinstance(raw_components, list) else ()
            parsed[item_id] = ItemDefinition(
                item_id=item_id,
                name=name,
                is_shop_item=is_shop_item,
                cost=cost,
                tier=tier,
                category=category,
                item_type=item_type,
                class_name=class_name,
                component_items=components,
                disabled=disabled,
            )
        return cls(parsed, source=source, verified=bool(parsed), client_version=client_version)

    @classmethod
    def from_catalog_file(cls, path: Path | str) -> "ItemCatalog":
        """Load either structured ``audit/item_catalog.json`` or raw ``catalog/items.json``."""
        file_path = Path(path)
        payload = json.loads(file_path.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            return cls.from_assets_items_json(payload, source=str(file_path))
        if isinstance(payload, Mapping):
            if isinstance(payload.get("items"), Mapping):
                return cls.from_dict(payload)
            if isinstance(payload.get("items"), list):
                return cls.from_assets_items_json(
                    payload["items"],
                    source=str(payload.get("source") or file_path),
                    client_version=parse_optional_int(payload.get("client_version")),
                )
        raise DecodeError(f"Unsupported item catalog file structure: {file_path}")


@dataclass(frozen=True)
class UpgradeInfoSpec:
    """Explicit verified semantics for packed ``m_vecAbilityUpgradeState`` arrays.

    Must NOT be constructed with guessed bitmasks for production data; use only after
    verifying against upstream parser code and real match telemetry, or in unit-test
    fixtures explicitly tagged as synthetic fixtures.
    """

    verified: bool
    source_reference: str
    item_id_element_width: int | None = None
    upgrade_info_element_width: int | None = None
    item_id_schema_is_blob: bool = False
    upgrade_info_schema_is_blob: bool = False
    is_owned_entry: Callable[[int, int | None, ItemDefinition | None], bool] | None = None
    slot_positions_verified: bool = False


@dataclass(frozen=True)
class ControllerUpgradesSpec:
    """Explicit verified semantics for ``CCitadelPlayerController.m_PlayerDataGlobal__m_vecUpgrades``.

    Empirically in match 139660720, ``m_vecUpgrades`` holds 64-bit little-endian shop item IDs
    while ``connected_state == 0`` (2,895/2,895 connected rows), but freezes when
    ``connected_state != 0``. Fail closed whenever ``require_connected=True`` and
    ``connected_state`` is non-zero.
    """

    verified: bool
    source_reference: str
    element_width: int = 8
    schema_is_blob: bool = False
    require_connected: bool = True
    allow_unknown_ids: bool = False
    slot_positions_verified: bool = False


@dataclass(frozen=True)
class PlayerInventoryState:
    availability: str  # "verified" | "raw_unverified" | "inconsistent" | "unavailable" | "stale_disconnected"
    owned_item_ids: tuple[int, ...] | None = None
    owned_item_count: int | None = None
    owned_item_value: int | None = None
    tier_counts: dict[int, int] | None = None
    unknown_item_ids: tuple[int, ...] = ()
    non_shop_ids_filtered: int | None = None
    slot_positions_available: bool = False
    raw_item_ids: tuple[int | None, ...] | None = None
    raw_upgrade_info: tuple[int | None, ...] | None = None
    unresolved_reasons: tuple[str, ...] = ()

    @property
    def available(self) -> bool:
        return self.availability == "verified"

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "availability": self.availability,
            "owned_item_ids": list(self.owned_item_ids) if self.owned_item_ids is not None else None,
            "owned_item_count": self.owned_item_count,
            "owned_item_value": self.owned_item_value,
            "tier_counts": dict(self.tier_counts) if self.tier_counts is not None else None,
            "unknown_item_ids": list(self.unknown_item_ids),
            "non_shop_ids_filtered": self.non_shop_ids_filtered,
            "slot_positions_available": self.slot_positions_available,
            "unresolved_reasons": list(self.unresolved_reasons),
        }


class InventoryDecoder:
    """Decode player inventory strictly from verified spec + catalog; fail safe otherwise."""

    def __init__(
        self,
        *,
        upgrade_spec: UpgradeInfoSpec | None = None,
        catalog: ItemCatalog | None = None,
    ):
        self.upgrade_spec = upgrade_spec
        self.catalog = catalog

    def decode(self, raw_item_ids_field: Any, raw_upgrade_info_field: Any) -> PlayerInventoryState:
        if raw_item_ids_field is None and raw_upgrade_info_field is None:
            return PlayerInventoryState(
                availability="unavailable",
                slot_positions_available=False,
                unresolved_reasons=("Inventory upgrade arrays are null/absent",),
            )

        spec = self.upgrade_spec
        catalog = self.catalog
        item_width = spec.item_id_element_width if spec else None
        info_width = spec.upgrade_info_element_width if spec else None
        item_blob = spec.item_id_schema_is_blob if spec else False
        info_blob = spec.upgrade_info_schema_is_blob if spec else False

        decoded_ids = decode_uint_array(
            raw_item_ids_field,
            element_width=item_width,
            schema_is_binary_blob=item_blob,
        )
        decoded_info = decode_uint_array(
            raw_upgrade_info_field,
            element_width=info_width,
            schema_is_binary_blob=info_blob,
        )

        if spec is None or not spec.verified or spec.is_owned_entry is None or catalog is None or not catalog.verified:
            reasons: list[str] = []
            if spec is None or not spec.verified or spec.is_owned_entry is None:
                reasons.append("UpgradeInfoSpec bit/entry ownership semantics are unverified")
            if catalog is None or not catalog.verified:
                reasons.append("Verified shop item catalog is unavailable to separate items from abilities")
            reasons.extend(decoded_ids.errors)
            reasons.extend(decoded_info.errors)
            return PlayerInventoryState(
                availability="raw_unverified",
                owned_item_ids=None,
                owned_item_count=None,
                owned_item_value=None,
                tier_counts=None,
                slot_positions_available=False,
                raw_item_ids=decoded_ids.values,
                raw_upgrade_info=decoded_info.values,
                unresolved_reasons=tuple(reasons),
            )

        if not decoded_ids.is_decoded or not decoded_info.is_decoded:
            reasons = list(decoded_ids.errors) + list(decoded_info.errors)
            if decoded_ids.is_null or decoded_info.is_null:
                reasons.append("One of item_ids / upgrade_info arrays is null")
            return PlayerInventoryState(
                availability="inconsistent",
                slot_positions_available=False,
                raw_item_ids=decoded_ids.values,
                raw_upgrade_info=decoded_info.values,
                unresolved_reasons=tuple(reasons or ["Unable to decode both inventory arrays"]),
            )

        assert decoded_ids.values is not None and decoded_info.values is not None
        if len(decoded_ids.values) != len(decoded_info.values):
            return PlayerInventoryState(
                availability="inconsistent",
                slot_positions_available=False,
                raw_item_ids=decoded_ids.values,
                raw_upgrade_info=decoded_info.values,
                unresolved_reasons=(
                    f"Inventory array length mismatch: item_ids={len(decoded_ids.values)} "
                    f"vs upgrade_info={len(decoded_info.values)}",
                ),
            )

        owned_ids: list[int] = []
        unknown_ids: list[int] = []
        non_shop_filtered = 0
        for item_id, info_word in zip(decoded_ids.values, decoded_info.values):
            if item_id is None:
                continue
            item_def = catalog.get(item_id)
            if item_def is not None and not item_def.is_shop_item:
                non_shop_filtered += 1
                continue
            if not spec.is_owned_entry(item_id, info_word, item_def):
                continue
            owned_ids.append(item_id)
            if item_def is None:
                unknown_ids.append(item_id)

        # Compute cost and tier totals ONLY if every owned item has verified catalog metadata.
        owned_value: int | None = 0
        tier_counts: dict[int, int] | None = {}
        reasons_out: list[str] = []
        if unknown_ids:
            owned_value = None
            tier_counts = None
            reasons_out.append(f"Unknown item IDs absent from catalog: {sorted(set(unknown_ids))}")
        else:
            for item_id in owned_ids:
                item_def = catalog.get(item_id)
                assert item_def is not None
                if item_def.cost is None:
                    owned_value = None
                elif owned_value is not None:
                    owned_value += item_def.cost
                if item_def.tier is None:
                    tier_counts = None
                elif tier_counts is not None:
                    tier_counts[item_def.tier] = tier_counts.get(item_def.tier, 0) + 1

        if not spec.slot_positions_verified:
            reasons_out.append("Numbered inventory slot positions are not established")

        return PlayerInventoryState(
            availability="verified",
            owned_item_ids=tuple(owned_ids),
            owned_item_count=len(owned_ids),
            owned_item_value=owned_value,
            tier_counts=tier_counts,
            unknown_item_ids=tuple(sorted(set(unknown_ids))),
            non_shop_ids_filtered=non_shop_filtered,
            slot_positions_available=bool(spec.slot_positions_verified),
            raw_item_ids=decoded_ids.values,
            raw_upgrade_info=decoded_info.values,
            unresolved_reasons=tuple(reasons_out),
        )


def decode_controller_upgrades_inventory(
    raw_controller_upgrades: Any,
    *,
    spec: ControllerUpgradesSpec | None,
    catalog: ItemCatalog | None,
    connected_state: int | None = None,
) -> PlayerInventoryState:
    """Decode ``m_PlayerDataGlobal__m_vecUpgrades`` strictly under verified spec + connection guard."""
    if raw_controller_upgrades is None:
        return PlayerInventoryState(
            availability="unavailable",
            slot_positions_available=False,
            unresolved_reasons=("controller_upgrades_raw is null/absent",),
        )

    elem_width = spec.element_width if spec else 8
    is_blob = spec.schema_is_blob if spec else False
    decoded = decode_uint_array(
        raw_controller_upgrades,
        element_width=elem_width,
        schema_is_binary_blob=is_blob,
    )

    if spec is None or not spec.verified or catalog is None or not catalog.verified:
        reasons: list[str] = []
        if spec is None or not spec.verified:
            reasons.append("ControllerUpgradesSpec semantics are not marked verified")
        if catalog is None or not catalog.verified:
            reasons.append("Verified shop item catalog is unavailable")
        reasons.extend(decoded.errors)
        return PlayerInventoryState(
            availability="raw_unverified",
            slot_positions_available=False,
            raw_item_ids=decoded.values,
            unresolved_reasons=tuple(reasons),
        )

    if not decoded.is_decoded or decoded.values is None:
        return PlayerInventoryState(
            availability="inconsistent",
            slot_positions_available=False,
            raw_item_ids=decoded.values,
            unresolved_reasons=tuple(decoded.errors or ("Unable to decode controller_upgrades_raw",)),
        )

    if spec.require_connected and connected_state is not None and connected_state != 0:
        return PlayerInventoryState(
            availability="stale_disconnected",
            slot_positions_available=False,
            raw_item_ids=decoded.values,
            unresolved_reasons=(
                f"Controller m_iConnected={connected_state} != 0; m_vecUpgrades may be frozen/stale",
            ),
        )

    owned_ids: list[int] = []
    unknown_ids: list[int] = []
    non_shop_filtered = 0
    for item_id in decoded.values:
        if item_id is None:
            continue
        item_def = catalog.get(item_id)
        if item_def is not None and not item_def.is_shop_item:
            non_shop_filtered += 1
            continue
        owned_ids.append(item_id)
        if item_def is None:
            unknown_ids.append(item_id)

    if unknown_ids and not spec.allow_unknown_ids:
        return PlayerInventoryState(
            availability="inconsistent",
            slot_positions_available=False,
            unknown_item_ids=tuple(sorted(set(unknown_ids))),
            non_shop_ids_filtered=non_shop_filtered,
            raw_item_ids=decoded.values,
            unresolved_reasons=(f"Unknown item IDs in controller_upgrades_raw: {sorted(set(unknown_ids))}",),
        )

    owned_value: int | None = 0
    tier_counts: dict[int, int] | None = {}
    reasons_out: list[str] = []
    if unknown_ids:
        owned_value = None
        tier_counts = None
        reasons_out.append(f"Unknown item IDs absent from catalog: {sorted(set(unknown_ids))}")
    else:
        for item_id in owned_ids:
            item_def = catalog.get(item_id)
            assert item_def is not None
            if item_def.cost is None:
                owned_value = None
            elif owned_value is not None:
                owned_value += item_def.cost
            if item_def.tier is None:
                tier_counts = None
            elif tier_counts is not None:
                tier_counts[item_def.tier] = tier_counts.get(item_def.tier, 0) + 1

    if not spec.slot_positions_verified:
        reasons_out.append("Numbered inventory slot positions are not established")

    return PlayerInventoryState(
        availability="verified",
        owned_item_ids=tuple(owned_ids),
        owned_item_count=len(owned_ids),
        owned_item_value=owned_value,
        tier_counts=tier_counts,
        unknown_item_ids=tuple(sorted(set(unknown_ids))),
        non_shop_ids_filtered=non_shop_filtered,
        slot_positions_available=bool(spec.slot_positions_verified),
        raw_item_ids=decoded.values,
        unresolved_reasons=tuple(reasons_out),
    )


@dataclass(frozen=True)
class ClockContext:
    tick: int
    tick_rate: float
    elapsed_seconds: float | None
    game_start_time: float | None = None
    total_paused_ticks: int = 0
    paused: bool = False
    pause_start_tick: int = 0
    clock_seconds: float | None = None
    time_origin: str = TIME_ORIGIN_SERVER_ABSOLUTE
    game_state: int | None = None

    def __post_init__(self) -> None:
        if self.time_origin not in VALID_TIME_ORIGINS:
            raise ValueError(f"Invalid time_origin {self.time_origin!r}; expected one of {sorted(VALID_TIME_ORIGINS)}")

    @property
    def effective_tick(self) -> int:
        if self.paused and self.pause_start_tick > 0:
            if self.time_origin == TIME_ORIGIN_MATCH_RELATIVE and self.game_start_time is not None:
                start_ticks = round(self.game_start_time * self.tick_rate)
                # Engine m_nPauseStartTick is server-absolute; convert to match-relative if >= start_ticks.
                rel_pause_tick = self.pause_start_tick - start_ticks if self.pause_start_tick >= start_ticks else self.pause_start_tick
                if rel_pause_tick > 0:
                    return min(self.tick, rel_pause_tick)
                return self.tick
            return min(self.tick, self.pause_start_tick)
        return self.tick

    @property
    def server_time_seconds(self) -> float:
        base = self.tick / self.tick_rate
        if self.time_origin == TIME_ORIGIN_MATCH_RELATIVE:
            return base + (self.game_start_time or 0.0)
        return base

    @property
    def paused_adjusted_server_time(self) -> float:
        base = (self.effective_tick - self.total_paused_ticks) / self.tick_rate
        if self.time_origin == TIME_ORIGIN_MATCH_RELATIVE:
            return base + (self.game_start_time or 0.0)
        return base

    @property
    def engine_time_seconds(self) -> float:
        return self.paused_adjusted_server_time

    @property
    def is_game_in_progress(self) -> bool | None:
        return None if self.game_state is None else (self.game_state == 7)

    @property
    def is_game_ended(self) -> bool | None:
        return None if self.game_state is None else (self.game_state >= 8)


@dataclass(frozen=True)
class TimingSemanticsSpec:
    """Explicit verified semantics for death/respawn timestamps and ``m_lifeState``."""

    verified: bool
    source_reference: str
    alive_life_states: frozenset[int] = field(default_factory=frozenset)
    dead_life_states: frozenset[int] = field(default_factory=frozenset)
    respawn_time_basis: str = "unverified"
    allow_positive_controller_health_as_alive: bool = False
    allow_controller_alive_fallback: bool = False
    require_unpaused: bool = False
    fail_closed_dead_while_paused: bool = False
    # Allowed bases when verified:
    # "server_time_seconds", "paused_adjusted_server_time", "engine_time_seconds",
    # "match_elapsed_seconds", "remaining_seconds"


@dataclass(frozen=True)
class PlayerLifeState:
    availability: str  # "verified" | "raw_unverified" | "conflict" | "unavailable"
    alive: bool | None = None
    respawn_remaining_s: float | None = None
    controller_health: int | None = None
    pawn_health: int | None = None
    pawn_life_state: int | None = None
    controller_respawn_time: float | None = None
    pawn_respawn_time: float | None = None
    pawn_death_time: float | None = None
    unresolved_reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "availability": self.availability,
            "alive": self.alive,
            "respawn_remaining_s": self.respawn_remaining_s,
            "controller_health": self.controller_health,
            "pawn_health": self.pawn_health,
            "pawn_life_state": self.pawn_life_state,
            "controller_respawn_time": self.controller_respawn_time,
            "pawn_respawn_time": self.pawn_respawn_time,
            "pawn_death_time": self.pawn_death_time,
            "unresolved_reasons": list(self.unresolved_reasons),
        }


def compute_respawn_remaining(
    raw_respawn_time: float | None,
    clock: ClockContext,
    basis: str,
) -> float | None:
    """Compute remaining respawn seconds ONLY for an explicitly verified clock basis."""
    if raw_respawn_time is None or not math.isfinite(raw_respawn_time):
        return None
    if basis == "unverified":
        return None
    if raw_respawn_time <= 0.0:
        return 0.0
    if basis == "remaining_seconds":
        return round(max(0.0, raw_respawn_time), 3)
    if basis == "server_time_seconds":
        return round(max(0.0, raw_respawn_time - clock.server_time_seconds), 3)
    if basis in ("paused_adjusted_server_time", "engine_time_seconds"):
        return round(max(0.0, raw_respawn_time - clock.paused_adjusted_server_time), 3)
    if basis == "match_elapsed_seconds":
        if clock.elapsed_seconds is None:
            return None
        return round(max(0.0, raw_respawn_time - clock.elapsed_seconds), 3)
    raise ValueError(f"Unsupported respawn_time_basis: {basis!r}")


class LifeStateDecoder:
    """Decode player alive/dead status and respawn remaining seconds without fabrication."""

    def __init__(self, *, timing_spec: TimingSemanticsSpec | None = None):
        self.timing_spec = timing_spec

    def decode(
        self,
        controller_row: Mapping[str, Any],
        pawn_row: Mapping[str, Any] | None,
        clock: ClockContext,
    ) -> PlayerLifeState:
        ctrl_health = parse_optional_int(controller_row.get("controller_health"))
        ctrl_respawn = parse_optional_float(controller_row.get("controller_respawn_time"))
        ctrl_alive_raw = parse_optional_bool(controller_row.get("controller_alive_raw"))
        try:
            conn_state = decode_connected_state(controller_row.get("connected_state"))
        except BinaryDecodeError:
            conn_state = None
        controller_disconnected = conn_state is not None and conn_state != 0

        pawn_health = parse_optional_int(pawn_row.get("pawn_health")) if pawn_row else None
        pawn_life = parse_optional_int(pawn_row.get("pawn_life_state")) if pawn_row else None
        pawn_respawn = parse_optional_float(pawn_row.get("pawn_respawn_time")) if pawn_row else None
        pawn_death = parse_optional_float(pawn_row.get("pawn_death_time")) if pawn_row else None

        has_any_signal = any(
            val is not None
            for val in (ctrl_health, ctrl_respawn, ctrl_alive_raw, pawn_health, pawn_life, pawn_respawn, pawn_death)
        )
        if not has_any_signal:
            return PlayerLifeState(
                availability="unavailable",
                unresolved_reasons=("No death, respawn, health, or life_state fields observed",),
            )

        spec = self.timing_spec
        if spec is None or not spec.verified:
            return PlayerLifeState(
                availability="raw_unverified",
                alive=None,
                respawn_remaining_s=None,
                controller_health=ctrl_health,
                pawn_health=pawn_health,
                pawn_life_state=pawn_life,
                controller_respawn_time=ctrl_respawn,
                pawn_respawn_time=pawn_respawn,
                pawn_death_time=pawn_death,
                unresolved_reasons=(
                    "m_lifeState enum values and m_flRespawnTime clock basis are not yet verified",
                ),
            )

        if spec.require_unpaused and (clock.paused or clock.total_paused_ticks > 0):
            return PlayerLifeState(
                availability="raw_unverified",
                alive=None,
                respawn_remaining_s=None,
                controller_health=ctrl_health,
                pawn_health=pawn_health,
                pawn_life_state=pawn_life,
                controller_respawn_time=ctrl_respawn,
                pawn_respawn_time=pawn_respawn,
                pawn_death_time=pawn_death,
                unresolved_reasons=(
                    "Match pause occurred while pause respawn-timer semantics remain unverified",
                ),
            )

        reasons: list[str] = []
        pawn_alive: bool | None = None
        if pawn_life is not None:
            if pawn_life in spec.alive_life_states:
                pawn_alive = True
            elif pawn_life in spec.dead_life_states:
                pawn_alive = False
            else:
                reasons.append(f"Unmapped m_lifeState integer value: {pawn_life}")

        # Prefer pawn_respawn when pawn_row is linked because raw controllers can lag pawn by
        # 3-4 ticks on respawn or freeze when connected_state != 0.
        if pawn_row is not None and pawn_respawn is not None:
            raw_respawn = pawn_respawn
            respawn_source = "pawn"
        elif not controller_disconnected:
            raw_respawn = ctrl_respawn
            respawn_source = "controller"
        else:
            raw_respawn = None
            respawn_source = "none"

        respawn_rem = compute_respawn_remaining(raw_respawn, clock, spec.respawn_time_basis)
        timer_indicates_dead = respawn_rem is not None and respawn_rem > 0.0

        # Active pause: empirical replay proof only observed alive players during pauses;
        # dead / active-respawn countdown behavior during an active pause stays fail-closed.
        if clock.paused and spec.fail_closed_dead_while_paused:
            clearly_alive_while_paused = (
                (pawn_alive is True and not timer_indicates_dead)
                or (
                    pawn_alive is None
                    and spec.allow_controller_alive_fallback
                    and ctrl_alive_raw is True
                    and not controller_disconnected
                    and not timer_indicates_dead
                )
            )
            if not clearly_alive_while_paused:
                return PlayerLifeState(
                    availability="raw_unverified",
                    alive=None,
                    respawn_remaining_s=None,
                    controller_health=ctrl_health,
                    pawn_health=pawn_health,
                    pawn_life_state=pawn_life,
                    controller_respawn_time=ctrl_respawn,
                    pawn_respawn_time=pawn_respawn,
                    pawn_death_time=pawn_death,
                    unresolved_reasons=(
                        "Dead or active-respawn timer behavior during active pause is unproven",
                    ),
                )

        if pawn_alive is not None:
            if pawn_alive and timer_indicates_dead:
                return PlayerLifeState(
                    availability="conflict",
                    alive=None,
                    respawn_remaining_s=respawn_rem,
                    controller_health=ctrl_health,
                    pawn_health=pawn_health,
                    pawn_life_state=pawn_life,
                    controller_respawn_time=ctrl_respawn,
                    pawn_respawn_time=pawn_respawn,
                    pawn_death_time=pawn_death,
                    unresolved_reasons=(
                        f"Conflict: pawn m_lifeState indicates alive while {respawn_source} respawn timer > 0",
                    ),
                )
            alive_result: bool | None = pawn_alive
            if alive_result:
                respawn_rem = 0.0 if respawn_rem is not None else None
        elif spec.allow_controller_alive_fallback and ctrl_alive_raw is not None and not controller_disconnected:
            if ctrl_alive_raw and timer_indicates_dead:
                return PlayerLifeState(
                    availability="conflict",
                    alive=None,
                    respawn_remaining_s=respawn_rem,
                    controller_health=ctrl_health,
                    pawn_health=pawn_health,
                    pawn_life_state=pawn_life,
                    controller_respawn_time=ctrl_respawn,
                    pawn_respawn_time=pawn_respawn,
                    pawn_death_time=pawn_death,
                    unresolved_reasons=("Conflict: controller m_bAlive=True while respawn timer > 0",),
                )
            alive_result = ctrl_alive_raw
            if alive_result:
                respawn_rem = 0.0 if respawn_rem is not None else None
        elif timer_indicates_dead:
            alive_result = False
        elif (
            spec.allow_positive_controller_health_as_alive
            and not controller_disconnected
            and ctrl_health is not None
            and ctrl_health > 0
            and respawn_rem == 0.0
        ):
            alive_result = True
        else:
            alive_result = None
            reasons.append("Cannot establish alive/dead status without verified pawn life state or active respawn timer")

        return PlayerLifeState(
            availability="verified" if alive_result is not None else "unavailable",
            alive=alive_result,
            respawn_remaining_s=respawn_rem,
            controller_health=ctrl_health,
            pawn_health=pawn_health,
            pawn_life_state=pawn_life,
            controller_respawn_time=ctrl_respawn,
            pawn_respawn_time=pawn_respawn,
            pawn_death_time=pawn_death,
            unresolved_reasons=tuple(reasons),
        )
