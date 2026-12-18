"""Aturan penamaan, retensi 14 hari, dan pemangkasan kolam berkas backup (tanpa basis data)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import get_settings
from app.infrastructure.backup.layanan import GalatBackup, LayananBackup
from app.infrastructure.backup.manifest import Meta, berkas_terpakai, buat_nama, nama_valid, pilih_hapus

SEKARANG = datetime(2026, 10, 21, 0, 0, tzinfo=UTC)


def _meta(hari_lalu: float, jenis: str = "harian", **kw) -> Meta:
    waktu = SEKARANG - timedelta(days=hari_lalu)
    return Meta(
        nama=buat_nama(waktu, jenis),
        jenis=jenis,
        dibuat_pada=waktu,
        oleh=None,
        versi_app="t",
        revisi_alembic=None,
        ukuran_db=3,
        sha256_db="x",
        jumlah_objek=0,
        ukuran_objek=0,
        sertakan_berkas=True,
        **kw,
    )


def test_nama_memakai_waktu_wib_dan_hanya_bentuk_baku_yang_valid():
    assert buat_nama(datetime(2026, 10, 20, 17, 0, tzinfo=UTC), "harian") == "20261021-000000-harian"  # 00:00 WIB
    for ok in ("20261021-000000-harian", "20261021-010203-manual", "20261021-235959-pra-pulih"):
        assert nama_valid(ok)
    for buruk in ("../etc", "20261021-000000-harian/../x", "20261021-000000-lain", "20261021000000-harian", "", "/20261021-000000-harian"):
        assert not nama_valid(buruk)


def test_pilih_hapus_menyisakan_14_hari_terakhir():
    daftar = [_meta(h) for h in (0, 1, 13, 14.5, 15, 30)]
    hapus = pilih_hapus(daftar, SEKARANG, 14)
    assert sorted(hapus) == sorted(m.nama for m in daftar if (SEKARANG - m.dibuat_pada).days >= 14)
    assert len(hapus) == 3


def test_backup_terbaru_tidak_pernah_dihapus_walau_sudah_tua():
    """Penjadwalan yang berhenti >14 hari tidak boleh menyisakan nol backup."""
    daftar = [_meta(20), _meta(40), _meta(60)]
    assert pilih_hapus(daftar, SEKARANG, 14) == sorted(m.nama for m in daftar[1:])
    assert pilih_hapus([], SEKARANG, 14) == []


def test_berkas_terpakai_gabungan_semua_backup():
    assert berkas_terpakai([[{"berkas": "a"}, {"berkas": "b"}], [{"berkas": "b"}, {"berkas": "c"}], []]) == {"a", "b", "c"}


@pytest.fixture
def layanan(tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield LayananBackup()
    get_settings.cache_clear()


def _tulis(layanan: LayananBackup, meta: Meta, objek: list[dict]) -> None:
    d = layanan.akar / meta.nama
    d.mkdir(parents=True)
    (d / "db.dump").write_bytes(b"dump")
    (d / "meta.json").write_text(json.dumps(meta.ke_dict()))
    (d / "objek.json").write_text(json.dumps(objek))


def test_pangkas_menghapus_backup_lama_dan_berkas_kolam_yatim(layanan):
    baru, lama = _meta(1), _meta(20)
    # daftar() memakai waktu nyata: geser meta agar relatif terhadap "sekarang" sungguhan
    for m, hari in ((baru, 1), (lama, 20)):
        object.__setattr__(m, "dibuat_pada", datetime.now(UTC) - timedelta(days=hari))
    _tulis(layanan, baru, [{"berkas": "dipakai"}])
    _tulis(layanan, lama, [{"berkas": "yatim"}, {"berkas": "dipakai"}])
    layanan.kolam.mkdir()
    for n in ("dipakai", "yatim"):
        (layanan.kolam / n).write_bytes(b"x")
    (layanan.kolam / "indeks.json").write_text(json.dumps({"dipakai": {}, "yatim": {}}))

    assert layanan.pangkas() == [lama.nama]
    assert not (layanan.akar / lama.nama).exists() and (layanan.akar / baru.nama).exists()
    assert (layanan.kolam / "dipakai").exists() and not (layanan.kolam / "yatim").exists()
    assert json.loads((layanan.kolam / "indeks.json").read_text()) == {"dipakai": {}}
    assert [r["aksi"] for r in layanan.riwayat()] == ["hapus"]


def test_daftar_mengabaikan_folder_tidak_utuh_dan_nama_asing(layanan):
    ok = _meta(1)
    object.__setattr__(ok, "dibuat_pada", datetime.now(UTC))
    _tulis(layanan, ok, [])
    (layanan.akar / f".{ok.nama}.tmp").mkdir()  # sisa proses yang terhenti
    (layanan.akar / "20261020-000000-harian").mkdir()  # tanpa db.dump/meta.json
    (layanan.akar / "sembarang").mkdir()
    assert [m.nama for m in layanan.daftar()] == [ok.nama]


def test_pulihkan_menolak_nama_tidak_sah_dan_tidak_ada(layanan):
    with pytest.raises(GalatBackup, match="tidak sah"):
        layanan.periksa_pulih("../../etc/passwd")
    with pytest.raises(GalatBackup, match="tidak ditemukan"):
        layanan.periksa_pulih("20261021-000000-harian")
