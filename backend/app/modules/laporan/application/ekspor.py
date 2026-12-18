"""Ekspor dokumen (PDF/DOCX/XLSX). API hanya membuat catatan tugas; perenderan berat dijalankan Celery (antrean ``dokumen``)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select

from app.core import audit
from app.core.config import get_settings
from app.core.exceptions import AksesDitolak, KonflikStatus, TidakDitemukan
from app.core.permissions import SF, SP, D, K, Pemanggil
from app.core.unit_of_work import UnitOfWork
from app.modules.bukti.public import PenyimpananBerkas
from app.modules.laporan import public as laporan_public
from app.modules.laporan.domain.entities import (
    FormatEkspor,
    JenisEkspor,
    KeputusanValidasi,
    StatusTugas,
)
from app.modules.laporan.domain.ports import PenyusunCuplikan, PerenderDokumen
from app.modules.laporan.domain.rules import periksa_ekspor
from app.modules.laporan.infrastructure.models import EksporDokumen, LaporanPengajuan
from app.modules.pengguna import public as pengguna
from app.modules.penilaian import public as penilaian
from app.modules.referensi import public as referensi
from app.modules.siklus import public as siklus

logger = logging.getLogger(__name__)


def _sekarang() -> datetime:
    return datetime.now(UTC)


class LayananEkspor:
    def __init__(
        self,
        uow: UnitOfWork,
        penyusun: PenyusunCuplikan,
        penyimpanan: PenyimpananBerkas,
        perender: PerenderDokumen | None = None,
        kirim: Callable[..., str | None] | None = None,
    ):
        self.uow, self.session = uow, uow.session
        self.penyusun, self.penyimpanan, self.perender, self.kirim = penyusun, penyimpanan, perender, kirim

    @staticmethod
    def _dict(e: EksporDokumen) -> dict[str, Any]:
        return {
            "id": e.id,
            "status": e.status,
            "jenis": e.jenis,
            "format": e.format,
            "ukuran_byte": e.ukuran_byte,
            "metadata": e.metadata_,
            "galat": e.galat,
            "selesai_pada": e.selesai_pada,
            "created_at": e.created_at,
        }

    # ------------------------------------------------------------ API
    async def minta(self, pemanggil: Pemanggil, siklus_id: UUID, jenis: JenisEkspor, format_: FormatEkspor, final: bool) -> dict[str, Any]:
        pemanggil.wajib(D, K, SP, SF)
        sk = await siklus.ambil_ringkas_siklus(self.session, siklus_id)
        pemanggil.wajib_baca_prodi(sk.prodi_id)
        if jenis == JenisEkspor.GAP_ANALYSIS:
            pemanggil.wajib(D)
        lap = await laporan_public.ambil_atau_buat(self.session, siklus_id)
        periksa_ekspor(jenis, format_, final, lap.status)
        pengajuan_id = None
        if final:
            # Dokumen final selalu dari cuplikan pengajuan yang disetujui, bukan data yang sedang berjalan.
            pengajuan_id = (
                await self.session.execute(
                    select(LaporanPengajuan.id)
                    .where(LaporanPengajuan.laporan_id == lap.id, LaporanPengajuan.keputusan == KeputusanValidasi.DISETUJUI)
                    .order_by(LaporanPengajuan.nomor.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if pengajuan_id is None:
                raise KonflikStatus("Belum ada pengajuan yang disetujui.")
        async with self.uow:
            e = EksporDokumen(
                siklus_id=siklus_id,
                pengajuan_id=pengajuan_id,
                jenis=jenis,
                format=format_,
                diminta_oleh=pemanggil.id,
                metadata_={"final": final},
            )
            self.session.add(e)
            await self.session.flush()
            await audit.catat(
                self.session,
                "ekspor.minta",
                pemanggil=pemanggil,
                entitas="ekspor_dokumen",
                entitas_id=e.id,
                prodi_id=sk.prodi_id,
                detail={"jenis": jenis, "format": format_, "final": final},
            )
        task_id = self.kirim("simak.ekspor_dokumen", str(e.id), antrean="dokumen") if self.kirim else None
        async with self.uow:
            if task_id:
                e.task_id = task_id
            else:
                e.status, e.galat = StatusTugas.GAGAL, "Antrean tugas tidak tersedia. Coba lagi beberapa saat."
        return {"id": e.id, "status": e.status, "jenis": jenis, "format": format_}

    async def _muat_boleh_lihat(self, pemanggil: Pemanggil, ekspor_id: UUID) -> EksporDokumen:
        """Dokumen terakhir milik siklus bersifat bersama: pemohon, Dekan, dan siapa pun yang boleh membaca prodi siklus itu
        (kecuali gap analysis, khusus Dekan)."""
        e = await self.session.get(EksporDokumen, ekspor_id)
        if e is None:
            raise TidakDitemukan("Ekspor tidak ditemukan.")
        if e.diminta_oleh == pemanggil.id or pemanggil.punya(D):
            return e
        sk = await siklus.ambil_ringkas_siklus(self.session, e.siklus_id)
        if e.jenis != JenisEkspor.GAP_ANALYSIS and pemanggil.boleh_baca_prodi(sk.prodi_id):
            return e
        raise AksesDitolak(alasan="bukan_pemohon")

    async def terakhir(self, pemanggil: Pemanggil, siklus_id: UUID) -> list[dict[str, Any]]:
        """Dokumen terakhir yang berhasil dibuat per jenis (satu-satunya yang disimpan), beserta permintaan yang lebih baru
        yang belum jadi (antre/diproses) atau gagal. Dokumen lama otomatis diganti saat yang baru selesai."""
        pemanggil.wajib(D, K, SP, SF)
        sk = await siklus.ambil_ringkas_siklus(self.session, siklus_id)
        pemanggil.wajib_baca_prodi(sk.prodi_id)
        baris = (
            (
                await self.session.execute(
                    select(EksporDokumen).where(EksporDokumen.siklus_id == siklus_id).order_by(EksporDokumen.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        nama = await pengguna.nama_pengguna(self.session, [e.diminta_oleh for e in baris])
        hasil: list[dict[str, Any]] = []
        for jenis in JenisEkspor:
            if jenis == JenisEkspor.GAP_ANALYSIS and not pemanggil.punya(D):
                continue
            milik = [e for e in baris if e.jenis == jenis]
            jadi = next((e for e in milik if e.status == StatusTugas.SELESAI and e.objek_key), None)
            baru = next((e for e in milik if e.status != StatusTugas.SELESAI and (jadi is None or e.created_at > jadi.created_at)), None)
            if jadi is None and baru is None:
                continue
            hasil.append(
                {
                    "jenis": jenis,
                    "dokumen": {**self._dict(jadi), "diminta_oleh": nama.get(jadi.diminta_oleh)} if jadi else None,
                    "permintaan_baru": {**self._dict(baru), "diminta_oleh": nama.get(baru.diminta_oleh)} if baru else None,
                }
            )
        return hasil

    async def status(self, pemanggil: Pemanggil, ekspor_id: UUID) -> dict[str, Any]:
        return self._dict(await self._muat_boleh_lihat(pemanggil, ekspor_id))

    async def unduh(self, pemanggil: Pemanggil, ekspor_id: UUID) -> dict[str, Any]:
        e = await self._muat_boleh_lihat(pemanggil, ekspor_id)
        if e.status != StatusTugas.SELESAI or not e.objek_key:
            raise KonflikStatus("Dokumen belum selesai dibuat.")
        kedaluwarsa = timedelta(minutes=get_settings().url_sementara_menit)
        nama = e.objek_key.rsplit("/", 1)[-1]
        return {
            "url": self.penyimpanan.url_unduh(e.objek_key, nama, kedaluwarsa),
            "nama_berkas": nama,
            "kedaluwarsa_pada": _sekarang() + kedaluwarsa,
        }

    # ------------------------------------------------------------ worker
    async def proses(self, ekspor_id: UUID) -> None:
        """Dijalankan Celery. Hasil ditulis ke tabel ``ekspor_dokumen`` sehingga status dapat dibaca API tanpa backend hasil Celery."""
        assert self.perender is not None
        e = await self.session.get(EksporDokumen, ekspor_id)
        if e is None:
            return
        e.status = StatusTugas.DIPROSES
        await self.session.commit()
        try:
            final = bool(e.metadata_.get("final"))
            sk = await siklus.ambil_ringkas_siklus(self.session, e.siklus_id)
            nomor: int | None = None
            if e.jenis == JenisEkspor.GAP_ANALYSIS:
                cuplikan: dict[str, Any] = await penilaian.hitung_gap_siklus(self.session, e.siklus_id)
                data_per = _sekarang()
            elif final and e.pengajuan_id:
                p = await self.session.get(LaporanPengajuan, e.pengajuan_id)
                assert p is not None and p.cuplikan is not None
                cuplikan, nomor, data_per = p.cuplikan, p.nomor, p.diajukan_pada
            else:
                cuplikan = await self.penyusun.susun(e.siklus_id)
                data_per = _sekarang()
            prodi = await referensi.ambil_prodi(self.session, sk.prodi_id)
            definisi_nama = cuplikan.get("instrumen") or {}
            metadata = {
                "final": final,
                "prodi": prodi.nama,
                "pengajuan_nomor": nomor,
                "data_per": data_per.isoformat(),
                "instrumen": f"{str(definisi_nama.get('lam', '')).replace('_', ' ')} {definisi_nama.get('kode_versi', '')}".strip(),
            }
            isi, _mime = self.perender.render(e.jenis, e.format, cuplikan, final=final, metadata=metadata)
            key = f"ekspor/{e.siklus_id}/{e.id}-{e.jenis.value}{'-final' if final else '-draf'}.{e.format.value}"
            await self.penyimpanan.simpan(key, isi, _mime)
            e.objek_key, e.ukuran_byte, e.metadata_ = key, len(isi), metadata
            e.status, e.selesai_pada, e.galat = StatusTugas.SELESAI, _sekarang(), None
        except Exception as exc:
            logger.exception("Ekspor %s gagal", ekspor_id)
            e.status, e.galat, e.selesai_pada = StatusTugas.GAGAL, f"{type(exc).__name__}: {exc}"[:500], _sekarang()
        if e.status == StatusTugas.SELESAI:
            try:  # merapikan dokumen lama tidak boleh menggagalkan dokumen yang sudah jadi
                await self._pangkas_lainnya(e)
            except Exception:
                logger.warning("Gagal memangkas dokumen ekspor lama untuk siklus %s", e.siklus_id, exc_info=True)
        await self.session.commit()

    # ------------------------------------------------------------ hanya dokumen terakhir yang disimpan
    async def _hapus_objek(self, keys: list[str]) -> None:
        for key in keys:
            try:
                await self.penyimpanan.hapus(key)
            except Exception:  # berkas yang sudah hilang atau penyimpanan sesaat tak terjangkau tidak boleh menggagalkan ekspor
                logger.warning("Gagal menghapus berkas ekspor lama %s", key, exc_info=True)

    async def _pangkas_lainnya(self, terbaru: EksporDokumen) -> int:
        """Membuang dokumen lain (berkas + catatannya) untuk siklus dan jenis yang sama setelah ``terbaru`` selesai. Permintaan yang
        masih antre/diproses dibiarkan: pemenangnya yang selesai paling akhir."""
        lama = (
            (
                await self.session.execute(
                    select(EksporDokumen).where(
                        EksporDokumen.siklus_id == terbaru.siklus_id,
                        EksporDokumen.jenis == terbaru.jenis,
                        EksporDokumen.id != terbaru.id,
                        EksporDokumen.status.in_([StatusTugas.SELESAI, StatusTugas.GAGAL]),
                    )
                )
            )
            .scalars()
            .all()
        )
        await self._hapus_objek([o.objek_key for o in lama if o.objek_key])
        if lama:
            await self.session.execute(delete(EksporDokumen).where(EksporDokumen.id.in_([o.id for o in lama])))
        return len(lama)

    async def pangkas_semua(self) -> int:
        """Perapian terjadwal: untuk tiap siklus dan jenis hanya dokumen selesai terbaru yang dipertahankan; catatan gagal dan
        permintaan macet (> 1 hari) dibuang. Mengembalikan jumlah catatan yang dibuang."""
        baris = (await self.session.execute(select(EksporDokumen).order_by(EksporDokumen.created_at.desc()))).scalars().all()
        terbaru: dict[tuple[UUID, JenisEkspor], UUID] = {}
        buang: list[EksporDokumen] = []
        batas = _sekarang() - timedelta(days=1)
        for e in baris:
            kunci = (e.siklus_id, e.jenis)
            if e.status == StatusTugas.SELESAI and e.objek_key:
                if kunci in terbaru:
                    buang.append(e)
                else:
                    terbaru[kunci] = e.id
            elif e.status == StatusTugas.GAGAL or e.created_at < batas:
                buang.append(e)
        await self._hapus_objek([e.objek_key for e in buang if e.objek_key])
        if buang:
            await self.session.execute(delete(EksporDokumen).where(EksporDokumen.id.in_([e.id for e in buang])))
            await self.session.commit()
        return len(buang)

    async def buang_objek_yatim(self, umur_min: timedelta = timedelta(days=1)) -> int:
        """Membuang berkas ekspor di penyimpanan yang tidak dirujuk catatan mana pun (sisa kegagalan hapus atau penghapusan manual
        di basis data). Berkas yang lebih muda dari ``umur_min`` dibiarkan karena bisa jadi baru disimpan dan catatannya belum tercommit."""
        dipakai = set((await self.session.execute(select(EksporDokumen.objek_key).where(EksporDokumen.objek_key.is_not(None)))).scalars())
        batas = _sekarang() - umur_min
        yatim = [k for k, waktu in await self.penyimpanan.daftar_objek("ekspor/") if k not in dipakai and waktu < batas]
        await self._hapus_objek(yatim)
        return len(yatim)
