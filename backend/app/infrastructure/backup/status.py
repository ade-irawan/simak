"""Koordinasi lewat Redis: kunci kerja (satu operasi sekaligus), status tugas, dan mode pemeliharaan.

Status disimpan di Redis, bukan basis data, karena pemulihan menimpa seluruh basis data.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import redis
import redis.asyncio as redis_async

from app.core.config import get_settings

KUNCI_KERJA = "simak:pemeliharaan:kerja"
KUNCI_MODE = "simak:pemeliharaan:mode"
KUNCI_TUGAS = "simak:pemeliharaan:tugas"


class SedangBerjalan(Exception):
    """Operasi backup/pemulihan lain masih berjalan."""


def klien() -> redis.Redis:
    return redis.Redis.from_url(get_settings().redis_url, socket_timeout=3, decode_responses=True)


@contextmanager
def kunci_kerja(ttl_detik: int) -> Iterator[None]:
    r = klien()
    if not r.set(KUNCI_KERJA, "1", nx=True, ex=ttl_detik):
        raise SedangBerjalan
    try:
        yield
    finally:
        r.delete(KUNCI_KERJA)


def sedang_bekerja() -> bool:
    return bool(klien().exists(KUNCI_KERJA))


def atur_mode(aktif: bool, ttl_detik: int = 3 * 3600) -> None:
    r = klien()
    if aktif:
        r.set(KUNCI_MODE, "1", ex=ttl_detik)
    else:
        r.delete(KUNCI_MODE)


def atur_tugas(**isi: Any) -> dict[str, Any]:
    """Menggabungkan ``isi`` ke status tugas terkini. ``None`` menghapus kolom."""
    r = klien()
    sekarang = json.loads(r.get(KUNCI_TUGAS) or "{}")
    sekarang.update(isi)
    sekarang = {k: v for k, v in sekarang.items() if v is not None}
    sekarang["diperbarui"] = datetime.now(UTC).isoformat()
    r.set(KUNCI_TUGAS, json.dumps(sekarang), ex=7 * 86400)
    return sekarang


def mulai_tugas(**isi: Any) -> None:
    klien().delete(KUNCI_TUGAS)
    atur_tugas(mulai=datetime.now(UTC).isoformat(), status="berjalan", **isi)


def baca_tugas() -> dict[str, Any] | None:
    mentah = klien().get(KUNCI_TUGAS)
    return json.loads(mentah) if mentah else None


_klien_async: redis_async.Redis | None = None


async def mode_aktif() -> bool:
    """Dicek pada setiap permintaan API. Bila Redis tak terjangkau dianggap tidak dalam pemeliharaan, agar gangguan
    Redis tidak ikut mematikan seluruh API."""
    global _klien_async
    try:
        if _klien_async is None:
            _klien_async = redis_async.Redis.from_url(get_settings().redis_url, socket_timeout=1, decode_responses=True)
        return bool(await _klien_async.exists(KUNCI_MODE))
    except Exception:
        return False
