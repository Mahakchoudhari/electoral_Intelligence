"""Build complete, bounded Polling Identity V2 input from caller-supplied rows.

The caller must fetch every booth for each station and the complete AC village
catalogue. This module deliberately does no database access or silent slicing.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence


def _id(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{label} must be a positive integer")
    return value


def build_context(
    *, ac_no: int, ac_name: str | None,
    stations: Sequence[Mapping[str, Any]],
    village_catalogue: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Return a JSON-ready V2 context; reject omissions visible in supplied data.

    Each station needs ps_id, original_name, village_id/name and booths. Each
    booth needs booth_id, booth_no (ECI number), original_name, village_id/name.
    Village rows need village_id and name. The caller owns completeness of its
    database queries; this function never trims either booths or villages.
    """
    _id(ac_no, "ac_no")
    if not 1 <= len(stations) <= 30:
        raise ValueError("A context requires 1 to 30 polling stations")
    villages: list[dict[str, Any]] = []
    village_ids: set[int] = set()
    for row in village_catalogue:
        village_id = _id(row.get("village_id"), "village_id")
        name = row.get("name")
        if village_id in village_ids or not isinstance(name, str) or not name.strip():
            raise ValueError("Village catalogue has a duplicate ID or empty name")
        village_ids.add(village_id)
        locality_type = row.get("locality_type")
        if locality_type is not None and not isinstance(locality_type, str):
            raise ValueError("Village locality_type must be text or null")
        villages.append({"village_id": village_id, "name": name, "locality_type": locality_type})
    ps_ids: set[int] = set()
    booth_ids: set[int] = set()
    station_rows: list[dict[str, Any]] = []
    for station in stations:
        ps_id = _id(station.get("ps_id"), "ps_id")
        if ps_id in ps_ids:
            raise ValueError("Duplicate ps_id")
        ps_ids.add(ps_id)
        if "booths" not in station or not isinstance(station["booths"], (list, tuple)):
            raise ValueError(f"Station {ps_id} needs its complete booths list")
        original = station.get("original_name")
        if not isinstance(original, str):
            raise ValueError(f"Station {ps_id} needs original_name")
        booths = []
        for booth in station["booths"]:
            booth_id = _id(booth.get("booth_id"), "booth_id")
            if booth_id in booth_ids:
                raise ValueError("Duplicate booth_id")
            booth_ids.add(booth_id)
            booth_number = booth.get("booth_no", booth.get("eci_booth_number"))
            if "original_name" not in booth or ("booth_no" not in booth and "eci_booth_number" not in booth):
                raise ValueError(f"Booth {booth_id} needs original_name and booth_no")
            booths.append({
                "booth_id": booth_id,
                "eci_booth_number": booth_number,
                "original_name": booth["original_name"],
                "existing_village_id": booth.get("village_id", booth.get("existing_village_id")),
                "existing_village_name": booth.get("village_name", booth.get("existing_village_name")),
            })
        related = station.get("related_stations")
        related_rows = None
        if related is not None:
            if not isinstance(related, (list, tuple)):
                raise ValueError(f"Station {ps_id} related_stations must be a list")
            peer_ids: set[int] = set()
            related_rows = []
            for peer in related:
                peer_id = _id(peer.get("ps_id"), "related ps_id")
                peer_name = peer.get("original_name")
                if peer_id == ps_id or peer_id in peer_ids or not isinstance(peer_name, str):
                    raise ValueError(f"Invalid related station for ps_id {ps_id}")
                peer_ids.add(peer_id)
                peer_booths = peer.get("booths", [])
                if not isinstance(peer_booths, (list, tuple)):
                    raise ValueError("Related station booths must be a list")
                related_rows.append({
                    "ps_id": peer_id,
                    "original_name": peer_name,
                    "existing_village_id": peer.get("existing_village_id"),
                    "booths": [{"booth_id": _id(b.get("booth_id"), "related booth_id"),
                                "eci_booth_number": b.get("eci_booth_number"),
                                "original_name": b.get("original_name")}
                               for b in peer_booths],
                })
        station_row = {
            "ps_id": ps_id, "original_name": original,
            "existing_village_id": station.get("village_id", station.get("existing_village_id")),
            "existing_village_name": station.get("village_name", station.get("existing_village_name")),
            "booths": booths,
        }
        if related_rows is not None:
            station_row["related_stations"] = related_rows
        station_rows.append(station_row)
    return {
        "ac": {"ac_no": ac_no, "ac_name": ac_name},
        "stations": station_rows,
        "village_catalogue": villages,
    }
