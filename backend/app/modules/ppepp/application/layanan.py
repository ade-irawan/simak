"""Use case PPEPP: katalog standar SPM (Staf Fakultas, divalidasi Dekan), penetapan P1 (Dekan), tahapan P2–P5 (prodi).

Cakupan LAM: butir katalog ber-LAM hanya berlaku untuk prodi yang memakai LAM itu; butir tanpa LAM berlaku untuk semua prodi.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.core import audit
from app.core.exceptions import AksesDitolak, KonflikStatus, KonflikVersi, TidakDitemukan, ValidasiGagal
from app.core.permissions import SF, SP, D, K, Pemanggil
from app.core.unit_of_work import UnitOfWork
from app.modules.bukti import public as bukti
from app.modules.instrumen.public import TahapPpepp
from app.modules.laporan import public as laporan
from app.modules.ppepp.domain import rules
from app.modules.ppepp.domain.entities import (
    URUTAN_TAHAP,
    StatusPenetapan,
    StatusSiklusPpepp,
    StatusTahapan,
)
from app.modules.ppepp.domain.katalog import kunci_alami, prodi_termasuk
from app.modules.ppepp.infrastructure.models import (
    ButirStandarInstrumen,
    ButirStandarSpm,
    LuaranButirSpm,
    PenetapanButir,
    SiklusPpepp,
    StandarSpm,
    TahapanPpepp,
)
from app.modules.referensi import public as referensi


def _sekarang() -> datetime:
    return datetime.now(UTC)


def _dict(o: Any, *, kecuali: tuple[str, ...] = ()) -> dict[str, Any]:
    from sqlalchemy import inspect

    return {c.key: getattr(o, c.key) for c in inspect(o).mapper.column_attrs if c.key not in kecuali}


class LayananPpepp:
    def __init__(self, uow: UnitOfWork):
        self.uow, self.session = uow, uow.session

    # ============================================================ katalog standar
    async def _peta_lam(self) -> dict[UUID, dict[str, Any]]:
        return {lam.id: {"id": lam.id, "kode": lam.kode, "nama": lam.nama} for lam in await referensi.daftar_lam(self.session)}

    async def _peta_lam_butir(self, butir_ids: set[UUID]) -> dict[UUID, UUID | None]:
        if not butir_ids:
            return {}
        baris = await self.session.execute(select(ButirStandarSpm.id, ButirStandarSpm.lam_id).where(ButirStandarSpm.id.in_(butir_ids)))
        return {i: lam for i, lam in baris.all()}

    @staticmethod
    def _butir_dict(
        b: ButirStandarSpm, luaran: list[LuaranButirSpm], kaitan: list[UUID], peta_lam: dict[UUID, dict[str, Any]]
    ) -> dict[str, Any]:
        return _dict(b) | {
            "lam": peta_lam.get(b.lam_id) if b.lam_id else None,
            "luaran": [
                {"id": lu.id, "urutan": lu.urutan, "jenis_luaran": lu.jenis_luaran, "target": lu.target}
                for lu in sorted(luaran, key=lambda lu: lu.urutan)
            ],
            "instrumen_butir_ids": kaitan,
        }

    async def _muat_butir(self, butir_id: UUID) -> dict[str, Any]:
        b = await self.session.get(ButirStandarSpm, butir_id)
        if b is None:
            raise TidakDitemukan("Butir standar tidak ditemukan.")
        luaran = list((await self.session.execute(select(LuaranButirSpm).where(LuaranButirSpm.butir_standar_id == butir_id))).scalars())
        kaitan = list(
            (
                await self.session.execute(
                    select(ButirStandarInstrumen.instrumen_butir_id).where(ButirStandarInstrumen.butir_standar_id == butir_id)
                )
            ).scalars()
        )
        return self._butir_dict(b, luaran, kaitan, await self._peta_lam())

    async def daftar_standar(self) -> list[dict[str, Any]]:
        standar = (await self.session.execute(select(StandarSpm).order_by(StandarSpm.kode))).scalars().all()
        butir = sorted((await self.session.execute(select(ButirStandarSpm))).scalars().all(), key=lambda b: kunci_alami(b.nomor))
        luaran: dict[UUID, list[LuaranButirSpm]] = {}
        for lu in (await self.session.execute(select(LuaranButirSpm))).scalars():
            luaran.setdefault(lu.butir_standar_id, []).append(lu)
        peta_kaitan: dict[UUID, list[UUID]] = {}
        for k in (await self.session.execute(select(ButirStandarInstrumen))).scalars():
            peta_kaitan.setdefault(k.butir_standar_id, []).append(k.instrumen_butir_id)
        peta_lam = await self._peta_lam()
        hasil = []
        for st in standar:
            d = _dict(st)
            d["butir"] = [
                self._butir_dict(b, luaran.get(b.id, []), peta_kaitan.get(b.id, []), peta_lam) for b in butir if b.standar_id == st.id
            ]
            hasil.append(d)
        return hasil

    async def buat_standar(self, pemanggil: Pemanggil, data: Any) -> dict[str, Any]:
        pemanggil.wajib(SF)
        async with self.uow:
            s = StandarSpm(**data.model_dump(), created_by=pemanggil.id)
            self.session.add(s)
            try:
                await self.session.flush()
            except IntegrityError as exc:
                raise ValidasiGagal("Kode standar sudah dipakai.") from exc
            await audit.catat(self.session, "standar_spm.buat", pemanggil=pemanggil, entitas="standar_spm", entitas_id=s.id)
        return _dict(s) | {"butir": []}

    async def _standar(self, standar_id: UUID) -> StandarSpm:
        s = await self.session.get(StandarSpm, standar_id)
        if s is None:
            raise TidakDitemukan("Standar tidak ditemukan.")
        return s

    async def ubah_standar(self, pemanggil: Pemanggil, standar_id: UUID, data: Any) -> dict[str, Any]:
        pemanggil.wajib(SF)
        s = await self._standar(standar_id)
        async with self.uow:
            for k, v in data.model_dump(exclude_unset=True).items():
                setattr(s, k, v)
            s.divalidasi_oleh = s.divalidasi_pada = None  # perubahan katalog perlu divalidasi ulang oleh Dekan
            await audit.catat(self.session, "standar_spm.ubah", pemanggil=pemanggil, entitas="standar_spm", entitas_id=s.id)
        return _dict(s)

    async def validasi_standar(self, pemanggil: Pemanggil, standar_id: UUID) -> dict[str, Any]:
        pemanggil.wajib(D)
        s = await self._standar(standar_id)
        async with self.uow:
            s.divalidasi_oleh, s.divalidasi_pada = pemanggil.id, _sekarang()
            await audit.catat(self.session, "standar_spm.validasi", pemanggil=pemanggil, entitas="standar_spm", entitas_id=s.id)
        return _dict(s)

    async def _simpan_kaitan(self, butir_id: UUID, ids: list[UUID]) -> None:
        await self.session.execute(delete(ButirStandarInstrumen).where(ButirStandarInstrumen.butir_standar_id == butir_id))
        for i in set(ids):
            self.session.add(ButirStandarInstrumen(butir_standar_id=butir_id, instrumen_butir_id=i))

    async def _periksa_lam(self, lam_id: UUID | None) -> None:
        if lam_id is not None and lam_id not in await self._peta_lam():
            raise ValidasiGagal("LAM tidak ditemukan.")

    async def _butir_terpakai(self, butir_ids: list[UUID]) -> set[UUID]:
        """Butir yang sudah ditetapkan pada siklus PPEPP mana pun (termasuk yang dibatalkan: kaitannya tetap tercatat)."""
        if not butir_ids:
            return set()
        baris = await self.session.execute(
            select(PenetapanButir.butir_standar_id).where(PenetapanButir.butir_standar_id.in_(butir_ids)).distinct()
        )
        return set(baris.scalars())

    def _simpan_luaran(self, butir_id: UUID, luaran: list[Any]) -> None:
        for urut, lu in enumerate(luaran, start=1):
            self.session.add(LuaranButirSpm(butir_standar_id=butir_id, urutan=urut, jenis_luaran=lu["jenis_luaran"], target=lu["target"]))

    async def tambah_butir_standar(self, pemanggil: Pemanggil, standar_id: UUID, data: Any) -> dict[str, Any]:
        pemanggil.wajib(SF)
        s = await self._standar(standar_id)
        await self._periksa_lam(data.lam_id)
        isian = data.model_dump(exclude={"instrumen_butir_ids", "luaran"})
        luaran = [lu.model_dump() for lu in data.luaran]
        async with self.uow:
            b = ButirStandarSpm(standar_id=standar_id, **isian)
            self.session.add(b)
            try:
                await self.session.flush()
            except IntegrityError as exc:
                raise ValidasiGagal("Nomor butir sudah ada pada standar ini.") from exc
            self._simpan_luaran(b.id, luaran)
            await self._simpan_kaitan(b.id, data.instrumen_butir_ids)
            s.divalidasi_oleh = s.divalidasi_pada = None
            await audit.catat(self.session, "butir_standar.buat", pemanggil=pemanggil, entitas="butir_standar_spm", entitas_id=b.id)
        return await self._muat_butir(b.id)

    async def ubah_butir_standar(self, pemanggil: Pemanggil, butir_id: UUID, data: Any) -> dict[str, Any]:
        pemanggil.wajib(SF)
        b = await self.session.get(ButirStandarSpm, butir_id)
        if b is None:
            raise TidakDitemukan("Butir standar tidak ditemukan.")
        perubahan = data.model_dump(exclude_unset=True)
        ids = perubahan.pop("instrumen_butir_ids", None)
        luaran = perubahan.pop("luaran", None)
        for kolom_wajib in ("nomor", "pernyataan", "is_aktif"):
            if perubahan.get(kolom_wajib, "ada") is None:
                perubahan.pop(kolom_wajib)
        if "lam_id" in perubahan and perubahan["lam_id"] != b.lam_id:
            await self._periksa_lam(perubahan["lam_id"])
            if await self._butir_terpakai([b.id]):
                raise ValidasiGagal(
                    "Cakupan LAM tidak dapat diubah: butir ini sudah dipakai pada penetapan PPEPP. Buat butir baru bila perlu."
                )
        async with self.uow:
            for k, v in perubahan.items():
                setattr(b, k, v)
            if luaran is not None:
                await self.session.execute(delete(LuaranButirSpm).where(LuaranButirSpm.butir_standar_id == b.id))
                self._simpan_luaran(b.id, luaran)
            if ids is not None:
                await self._simpan_kaitan(b.id, ids)
            try:
                await self.session.flush()
            except IntegrityError as exc:
                raise ValidasiGagal("Nomor butir sudah ada pada standar ini.") from exc
            s = await self._standar(b.standar_id)
            s.divalidasi_oleh = s.divalidasi_pada = None
            await audit.catat(self.session, "butir_standar.ubah", pemanggil=pemanggil, entitas="butir_standar_spm", entitas_id=b.id)
        return await self._muat_butir(b.id)

    async def hapus_butir_standar(self, pemanggil: Pemanggil, ids: list[UUID]) -> dict[str, Any]:
        """Hapus massal. Butir yang sudah dipakai pada penetapan PPEPP dilewati (dilaporkan), yang lain dihapus."""
        pemanggil.wajib(SF)
        unik = list(dict.fromkeys(ids))
        ada = {b.id: b for b in (await self.session.execute(select(ButirStandarSpm).where(ButirStandarSpm.id.in_(unik)))).scalars()}
        terpakai = await self._butir_terpakai(list(ada))
        dilewati: list[dict[str, Any]] = []
        hapus: list[ButirStandarSpm] = []
        for i in unik:
            b = ada.get(i)
            if b is None:
                dilewati.append({"id": i, "nomor": None, "alasan": "Tidak ditemukan (mungkin sudah dihapus)."})
            elif i in terpakai:
                dilewati.append(
                    {"id": i, "nomor": b.nomor, "alasan": "Sudah dipakai pada penetapan PPEPP; nonaktifkan saja agar riwayatnya utuh."}
                )
            else:
                hapus.append(b)
        if hapus:
            async with self.uow:
                await self.session.execute(
                    delete(ButirStandarSpm).where(ButirStandarSpm.id.in_([b.id for b in hapus]))
                )  # luaran & kaitan ikut terhapus (CASCADE)
                for sid in {b.standar_id for b in hapus}:
                    st = await self._standar(sid)
                    st.divalidasi_oleh = st.divalidasi_pada = None
                await audit.catat(
                    self.session,
                    "butir_standar.hapus",
                    pemanggil=pemanggil,
                    entitas="butir_standar_spm",
                    detail={"jumlah": len(hapus), "nomor": [b.nomor for b in hapus], "dilewati": len(dilewati)},
                )
        return {"dihapus": len(hapus), "dilewati": dilewati}

    # ============================================================ siklus PPEPP
    async def daftar_siklus(self) -> list[dict[str, Any]]:
        baris = (await self.session.execute(select(SiklusPpepp).order_by(SiklusPpepp.tanggal_mulai.desc()))).scalars().all()
        return [_dict(s) for s in baris]

    async def _siklus(self, siklus_id: UUID) -> SiklusPpepp:
        s = await self.session.get(SiklusPpepp, siklus_id)
        if s is None:
            raise TidakDitemukan("Siklus PPEPP tidak ditemukan.")
        return s

    async def buat_siklus(self, pemanggil: Pemanggil, data: Any) -> dict[str, Any]:
        pemanggil.wajib(D)
        await referensi.ambil_tahun_akademik(self.session, data.tahun_akademik_id)
        sebelumnya = data.siklus_sebelumnya_id
        if sebelumnya is None:  # EC-22: hasil Peningkatan siklus lama menjadi baseline siklus baru
            sebelumnya = (
                await self.session.execute(
                    select(SiklusPpepp.id)
                    .where(SiklusPpepp.status != StatusSiklusPpepp.DIBATALKAN)
                    .order_by(SiklusPpepp.tanggal_mulai.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        async with self.uow:
            s = SiklusPpepp(**data.model_dump(exclude={"siklus_sebelumnya_id"}), siklus_sebelumnya_id=sebelumnya)
            self.session.add(s)
            await self.session.flush()
            await audit.catat(self.session, "siklus_ppepp.buat", pemanggil=pemanggil, entitas="siklus_ppepp", entitas_id=s.id)
        return _dict(s)

    @staticmethod
    def _wajib_tidak_dibatalkan(siklus: SiklusPpepp) -> None:
        if siklus.status == StatusSiklusPpepp.DIBATALKAN:
            raise KonflikStatus("Siklus PPEPP ini sudah dibatalkan.")

    @classmethod
    def _wajib_terbuka(cls, siklus: SiklusPpepp) -> None:
        """Siklus yang sudah selesai atau dibatalkan tidak menerima perubahan butir sasaran maupun isian tahapan."""
        cls._wajib_tidak_dibatalkan(siklus)
        if siklus.status == StatusSiklusPpepp.SELESAI:
            raise KonflikStatus("Siklus PPEPP sudah selesai.")

    async def batalkan_siklus(self, pemanggil: Pemanggil, siklus_id: UUID, alasan: str | None) -> dict[str, Any]:
        """Membatalkan siklus yang belum selesai: data tetap tersimpan sebagai arsip, tetapi tidak lagi dapat diubah,
        tidak tampil di dasbor, dan tidak menjadi baseline siklus berikutnya. Siklus yang sudah selesai hanya dapat dihapus."""
        pemanggil.wajib(D)
        siklus = await self._siklus(siklus_id)
        self._wajib_tidak_dibatalkan(siklus)
        if siklus.status == StatusSiklusPpepp.SELESAI:
            raise KonflikStatus("Siklus yang sudah selesai tidak dapat dibatalkan; hapus bila memang keliru.")
        sebelum = siklus.status.value
        async with self.uow:
            siklus.status = StatusSiklusPpepp.DIBATALKAN
            await audit.catat(
                self.session,
                "siklus_ppepp.batal",
                pemanggil=pemanggil,
                entitas="siklus_ppepp",
                entitas_id=siklus.id,
                detail={"nama": siklus.nama, "status_sebelumnya": sebelum, "alasan": alasan},
            )
        return _dict(siklus)

    async def _dampak(self, siklus: SiklusPpepp) -> dict[str, Any]:
        penetapan = (await self.session.execute(select(PenetapanButir).where(PenetapanButir.siklus_ppepp_id == siklus.id))).scalars().all()
        ids = [p.id for p in penetapan]
        tahapan = (
            (await self.session.execute(select(TahapanPpepp).where(TahapanPpepp.penetapan_butir_id.in_(ids)))).scalars().all()
            if ids
            else []
        )
        terisi = [
            t
            for t in tahapan
            if t.status != StatusTahapan.BELUM_MULAI or any((t.uraian, t.capaian_nilai, t.capaian_deskripsi, t.temuan, t.tindak_lanjut))
        ]
        n_bukti = sum(len(v) for v in (await bukti.bukti_tahapan(self.session, [t.id for t in tahapan])).values())
        turunan = (
            await self.session.execute(
                select(SiklusPpepp.id, SiklusPpepp.nama)
                .where(SiklusPpepp.siklus_sebelumnya_id == siklus.id)
                .order_by(SiklusPpepp.tanggal_mulai)
            )
        ).all()
        baseline = (
            (
                await self.session.execute(
                    select(func.count())
                    .select_from(PenetapanButir)
                    .where(PenetapanButir.baseline_dari_id.in_(ids), PenetapanButir.siklus_ppepp_id != siklus.id)
                )
            ).scalar_one()
            if ids
            else 0
        )
        ditetapkan = sum(1 for p in penetapan if p.status == StatusPenetapan.DITETAPKAN)
        return {
            "siklus": _dict(siklus),
            "penetapan": len(penetapan),
            "penetapan_ditetapkan": ditetapkan,
            "tahapan": len(tahapan),
            "tahapan_terisi": len(terisi),
            "bukti_tertaut": n_bukti,
            "siklus_turunan": [{"id": i, "nama": n} for i, n in turunan],
            "baseline_terpakai": baseline,
            "perlu_konfirmasi": ditetapkan > 0 or len(terisi) > 0,
        }

    async def dampak_siklus(self, pemanggil: Pemanggil, siklus_id: UUID) -> dict[str, Any]:
        """Isi siklus yang ikut hilang bila dihapus (bahan dialog konfirmasi)."""
        pemanggil.wajib(D)
        return await self._dampak(await self._siklus(siklus_id))

    async def hapus_siklus(self, pemanggil: Pemanggil, siklus_id: UUID, dengan_isian: bool) -> dict[str, Any]:
        """Menghapus siklus beserta butir sasaran dan tahapannya (bukti tetap tersimpan di pustaka). Siklus yang sudah
        memuat butir ditetapkan atau tahapan terisi hanya dihapus atas persetujuan eksplisit (``dengan_isian``)."""
        pemanggil.wajib(D)
        siklus = await self._siklus(siklus_id)
        dampak = await self._dampak(siklus)
        if dampak["perlu_konfirmasi"] and not dengan_isian:
            raise KonflikStatus(
                f"Siklus ini memuat {dampak['penetapan_ditetapkan']} butir yang sudah ditetapkan dan "
                f"{dampak['tahapan_terisi']} tahapan yang sudah diisi. Hapus dengan konfirmasi bila memang yang dimaksud.",
                details=[{k: dampak[k] for k in ("penetapan", "penetapan_ditetapkan", "tahapan", "tahapan_terisi", "bukti_tertaut")}],
            )
        sid, nama = siklus.id, siklus.nama  # objek ORM tidak dipakai lagi setelah baris dihapus
        ringkas = {
            "nama": nama,
            "status": siklus.status.value,
            **{k: dampak[k] for k in ("penetapan", "penetapan_ditetapkan", "tahapan", "tahapan_terisi", "bukti_tertaut")},
        }
        async with self.uow:
            # Siklus lain yang memakainya sebagai baseline: rantai disambung ke pendahulunya; nilai baseline yang
            # bersumber dari siklus ini ikut dilepas karena sumbernya sudah tiada.
            milik = select(PenetapanButir.id).where(PenetapanButir.siklus_ppepp_id == siklus.id)
            await self.session.execute(
                update(PenetapanButir).where(PenetapanButir.baseline_dari_id.in_(milik)).values(baseline_dari_id=None, baseline_nilai=None)
            )
            await self.session.execute(
                update(SiklusPpepp)
                .where(SiklusPpepp.siklus_sebelumnya_id == siklus.id)
                .values(siklus_sebelumnya_id=siklus.siklus_sebelumnya_id)
            )
            # Butir sasaran, tahapan, dan tautan buktinya ikut terhapus oleh ON DELETE CASCADE.
            await self.session.execute(delete(SiklusPpepp).where(SiklusPpepp.id == siklus.id))
            await audit.catat(
                self.session,
                "siklus_ppepp.hapus",
                pemanggil=pemanggil,
                entitas="siklus_ppepp",
                entitas_id=sid,
                detail=ringkas | {"baseline_dilepas": dampak["baseline_terpakai"]},
            )
        return {
            "id": sid,
            "nama": nama,
            "baseline_dilepas": dampak["baseline_terpakai"],
            **{k: dampak[k] for k in ("penetapan", "tahapan", "bukti_tertaut")},
        }

    # ------------------------------------------------------------ penetapan (P1)
    async def _baseline(
        self, siklus: SiklusPpepp, butir_standar_id: UUID, prodi_id: UUID | None
    ) -> tuple[PenetapanButir | None, Decimal | None]:
        if siklus.siklus_sebelumnya_id is None:
            return None, None
        sebelumnya = await self.session.get(SiklusPpepp, siklus.siklus_sebelumnya_id)
        if sebelumnya is None or sebelumnya.status == StatusSiklusPpepp.DIBATALKAN:
            return None, None  # siklus yang dibatalkan tidak menjadi sumber baseline
        lama = (
            (
                await self.session.execute(
                    select(PenetapanButir).where(
                        PenetapanButir.siklus_ppepp_id == siklus.siklus_sebelumnya_id,
                        PenetapanButir.butir_standar_id == butir_standar_id,
                        PenetapanButir.status == StatusPenetapan.DITETAPKAN,
                    )
                )
            )
            .scalars()
            .all()
        )
        if not lama:
            return None, None
        ids = [p.id for p in lama]
        q = select(func.avg(TahapanPpepp.capaian_nilai)).where(
            TahapanPpepp.penetapan_butir_id.in_(ids),
            TahapanPpepp.tahap == TahapPpepp.PENINGKATAN,
            TahapanPpepp.capaian_nilai.is_not(None),
        )
        if prodi_id:
            q = q.where(TahapanPpepp.prodi_id == prodi_id)
        rata = (await self.session.execute(q)).scalar_one_or_none()
        return lama[0], (Decimal(str(round(rata, 4))) if rata is not None else None)

    async def _ke_dict_penetapan(self, p: PenetapanButir, siklus: SiklusPpepp | None = None) -> dict[str, Any]:
        d = _dict(p)
        if p.baseline_dari_id:
            lama = await self.session.get(PenetapanButir, p.baseline_dari_id)
            sk = await self.session.get(SiklusPpepp, lama.siklus_ppepp_id) if lama else None
            d["baseline_dari"] = {"siklus": sk.nama if sk else None, "capaian_nilai": p.baseline_nilai}
        return d

    async def daftar_penetapan(self, pemanggil: Pemanggil, siklus_id: UUID, prodi_id: UUID | None) -> list[dict[str, Any]]:
        await self._siklus(siklus_id)
        stmt = select(PenetapanButir).where(
            PenetapanButir.siklus_ppepp_id == siklus_id, PenetapanButir.status != StatusPenetapan.DIBATALKAN
        )
        cakupan = pemanggil.cakupan_baca()
        if prodi_id:
            if not cakupan.mengizinkan(prodi_id):
                raise AksesDitolak(alasan="di_luar_cakupan_prodi")
            stmt = stmt.where((PenetapanButir.prodi_id == prodi_id) | PenetapanButir.prodi_id.is_(None))
        elif not cakupan.semua:
            stmt = stmt.where(PenetapanButir.prodi_id.in_(cakupan.prodi_ids) | PenetapanButir.prodi_id.is_(None))
        if not pemanggil.punya(D, SF):  # prodi hanya melihat butir yang sudah ditetapkan Dekan (US-C1)
            stmt = stmt.where(PenetapanButir.status == StatusPenetapan.DITETAPKAN)
        baris = (await self.session.execute(stmt.order_by(PenetapanButir.nomor_butir))).scalars().all()
        lam_butir = await self._peta_lam_butir({p.butir_standar_id for p in baris})
        relevan = [prodi_id] if prodi_id else (None if cakupan.semua else list(cakupan.prodi_ids))
        if relevan is not None:  # butir ber-LAM hanya tampil bagi prodi yang memakai LAM itu
            lam_prodi = {pr.id: pr.lam_id for pr in await referensi.daftar_prodi(self.session)}
            baris = [
                p
                for p in baris
                if p.prodi_id is not None
                or any(prodi_termasuk(lam_butir.get(p.butir_standar_id), lam_prodi[x]) for x in relevan if x in lam_prodi)
            ]
        peta_lam = await self._peta_lam()
        hasil = []
        for p in baris:
            lam = peta_lam.get(lam_butir.get(p.butir_standar_id) or UUID(int=0))
            hasil.append(await self._ke_dict_penetapan(p) | {"lam_kode": lam["kode"] if lam else None})
        return hasil

    async def tambah_penetapan(self, pemanggil: Pemanggil, siklus_id: UUID, data: Any) -> dict[str, Any]:
        pemanggil.wajib(D)
        siklus = await self._siklus(siklus_id)
        self._wajib_terbuka(siklus)
        bs = await self.session.get(ButirStandarSpm, data.butir_standar_id)
        if bs is None or not bs.is_aktif:
            raise ValidasiGagal("Butir standar tidak ditemukan atau tidak aktif.")
        standar = await self._standar(bs.standar_id)
        if standar.divalidasi_pada is None or not standar.is_aktif:
            raise ValidasiGagal("Standar belum divalidasi Dekan atau tidak aktif; validasi katalog lebih dulu.")
        if data.prodi_id:
            prodi = await referensi.ambil_prodi(self.session, data.prodi_id)
            if not prodi_termasuk(bs.lam_id, prodi.lam_id):
                lam_butir = (await self._peta_lam())[bs.lam_id]["kode"]
                raise ValidasiGagal(
                    f"Butir {bs.nomor} khusus prodi ber-LAM {lam_butir}, sedangkan {prodi.nama} memakai {prodi.lam_kode}. "
                    "Pilih prodi yang sesuai atau 'semua prodi' untuk menerapkannya ke prodi ber-LAM itu saja."
                )
        lama, baseline = await self._baseline(siklus, data.butir_standar_id, data.prodi_id)
        async with self.uow:
            p = PenetapanButir(
                siklus_ppepp_id=siklus_id,
                **data.model_dump(),
                baseline_dari_id=lama.id if lama else None,
                baseline_nilai=baseline,
            )
            self.session.add(p)
            try:
                await self.session.flush()
            except IntegrityError as exc:
                raise ValidasiGagal("Butir standar ini sudah ditetapkan pada siklus ini untuk cakupan yang sama.") from exc
            await audit.catat(
                self.session,
                "penetapan.buat",
                pemanggil=pemanggil,
                entitas="penetapan_butir",
                entitas_id=p.id,
                prodi_id=p.prodi_id,
                detail=data.model_dump(mode="json"),
            )
        return await self._ke_dict_penetapan(p)

    async def ubah_penetapan(self, pemanggil: Pemanggil, penetapan_id: UUID, patch: Any) -> dict[str, Any]:
        pemanggil.wajib(D)
        p = await self.session.get(PenetapanButir, penetapan_id)
        if p is None or p.status == StatusPenetapan.DIBATALKAN:
            raise TidakDitemukan("Penetapan tidak ditemukan.")
        if patch.row_version != p.row_version:
            raise KonflikVersi(details=[{"row_version": p.row_version, "data": await self._ke_dict_penetapan(p)}])
        self._wajib_tidak_dibatalkan(await self._siklus(p.siklus_ppepp_id))
        perubahan = patch.model_dump(exclude_unset=True, exclude={"row_version"})
        lama = {k: getattr(p, k) for k in perubahan}
        async with self.uow:
            for k, v in perubahan.items():
                setattr(p, k, v)
            try:
                await self.session.flush()
            except StaleDataError as exc:
                raise KonflikVersi() from exc
            # Perubahan butir sasaran tercatat berversi (nilai lama → baru) di log audit (US-C1).
            await audit.catat(
                self.session,
                "penetapan.ubah",
                pemanggil=pemanggil,
                entitas="penetapan_butir",
                entitas_id=p.id,
                prodi_id=p.prodi_id,
                detail={"lama": lama, "baru": perubahan, "row_version": p.row_version},
            )
        return await self._ke_dict_penetapan(p)

    async def batalkan_penetapan(self, pemanggil: Pemanggil, penetapan_id: UUID) -> dict[str, Any]:
        """Mengeluarkan butir sasaran yang masih draf dari siklus. Butir yang sudah ditetapkan sudah dipegang prodi
        (tahapan P2–P5 dibuat saat ditetapkan), sehingga tidak dapat dikeluarkan satu per satu."""
        pemanggil.wajib(D)
        p = await self.session.get(PenetapanButir, penetapan_id)
        if p is None or p.status == StatusPenetapan.DIBATALKAN:
            raise TidakDitemukan("Penetapan tidak ditemukan.")
        self._wajib_terbuka(await self._siklus(p.siklus_ppepp_id))
        if p.status != StatusPenetapan.DRAF:
            raise KonflikStatus("Butir sasaran yang sudah ditetapkan tidak dapat dibatalkan; batalkan seluruh siklus bila memang keliru.")
        async with self.uow:
            p.status = StatusPenetapan.DIBATALKAN
            await audit.catat(
                self.session,
                "penetapan.batal",
                pemanggil=pemanggil,
                entitas="penetapan_butir",
                entitas_id=p.id,
                prodi_id=p.prodi_id,
                detail={"nomor_butir": p.nomor_butir, "indikator": p.indikator, "target_nilai": p.target_nilai},
            )
        return await self._ke_dict_penetapan(p)

    async def tetapkan(self, pemanggil: Pemanggil, siklus_id: UUID) -> dict[str, Any]:
        pemanggil.wajib(D)
        siklus = await self._siklus(siklus_id)
        self._wajib_terbuka(siklus)
        draf = (
            (
                await self.session.execute(
                    select(PenetapanButir).where(PenetapanButir.siklus_ppepp_id == siklus_id, PenetapanButir.status == StatusPenetapan.DRAF)
                )
            )
            .scalars()
            .all()
        )
        if not draf:
            raise ValidasiGagal("Belum ada butir sasaran berstatus draf untuk ditetapkan.")
        semua_prodi = await referensi.daftar_prodi(self.session)
        lam_butir = await self._peta_lam_butir({p.butir_standar_id for p in draf})
        async with self.uow:
            baru = 0
            for p in draf:
                p.status, p.ditetapkan_oleh, p.ditetapkan_pada = StatusPenetapan.DITETAPKAN, pemanggil.id, _sekarang()
                sasaran = (
                    [p.prodi_id]
                    if p.prodi_id
                    else [pr.id for pr in semua_prodi if prodi_termasuk(lam_butir.get(p.butir_standar_id), pr.lam_id)]
                )
                for prodi in sasaran:
                    for tahap in URUTAN_TAHAP:
                        hasil = await self.session.execute(
                            pg_insert(TahapanPpepp)
                            .values(penetapan_butir_id=p.id, prodi_id=prodi, tahap=TahapPpepp(tahap.value))
                            .on_conflict_do_nothing()
                            .returning(TahapanPpepp.id)
                        )
                        baru += hasil.first() is not None
            if siklus.status == StatusSiklusPpepp.DRAF:
                siklus.status = StatusSiklusPpepp.DITETAPKAN
            siklus.ditetapkan_oleh, siklus.ditetapkan_pada = pemanggil.id, _sekarang()
            await audit.catat(
                self.session,
                "siklus_ppepp.tetapkan",
                pemanggil=pemanggil,
                entitas="siklus_ppepp",
                entitas_id=siklus.id,
                detail={"butir": len(draf), "tahapan_dibuat": baru},
            )
        return {"siklus_id": siklus.id, "status": siklus.status, "butir_ditetapkan": len(draf), "tahapan_dibuat": baru}

    async def selesaikan(self, pemanggil: Pemanggil, siklus_id: UUID) -> dict[str, Any]:
        pemanggil.wajib(D)
        siklus = await self._siklus(siklus_id)
        self._wajib_tidak_dibatalkan(siklus)
        async with self.uow:
            siklus.status = StatusSiklusPpepp.SELESAI
            await audit.catat(self.session, "siklus_ppepp.selesai", pemanggil=pemanggil, entitas="siklus_ppepp", entitas_id=siklus.id)
        return _dict(siklus)

    # ------------------------------------------------------------ tahapan (P2–P5)
    async def _penetapan_ditetapkan(self, penetapan_id: UUID) -> PenetapanButir:
        p = await self.session.get(PenetapanButir, penetapan_id)
        if p is None or p.status == StatusPenetapan.DIBATALKAN:
            raise TidakDitemukan("Butir sasaran tidak ditemukan.")
        return p

    async def tahapan(self, pemanggil: Pemanggil, penetapan_id: UUID, prodi_id: UUID | None) -> dict[str, Any]:
        p = await self._penetapan_ditetapkan(penetapan_id)
        cakupan = pemanggil.cakupan_baca()
        if p.prodi_id and not cakupan.mengizinkan(p.prodi_id):
            raise AksesDitolak(alasan="di_luar_cakupan_prodi")
        if prodi_id and not cakupan.mengizinkan(prodi_id):
            raise AksesDitolak(alasan="di_luar_cakupan_prodi")
        if p.status != StatusPenetapan.DITETAPKAN and not pemanggil.punya(D, SF):
            raise TidakDitemukan("Butir sasaran belum ditetapkan.")
        stmt = select(TahapanPpepp).where(TahapanPpepp.penetapan_butir_id == penetapan_id)
        if prodi_id:
            stmt = stmt.where(TahapanPpepp.prodi_id == prodi_id)
        elif not cakupan.semua:
            stmt = stmt.where(TahapanPpepp.prodi_id.in_(cakupan.prodi_ids))
        baris = (await self.session.execute(stmt)).scalars().all()
        urut = {t.value: i for i, t in enumerate(URUTAN_TAHAP)}
        siklus = await self._siklus(p.siklus_ppepp_id)
        return {
            "siklus": {"id": siklus.id, "nama": siklus.nama, "status": siklus.status},
            # Penetapan (P1) bersifat baca-saja bagi prodi.
            "penetapan": await self._ke_dict_penetapan(p) | {"dapat_disunting": False},
            "tahapan": [
                _dict(t) | {"tahap": t.tahap.value, "selisih_target": rules.selisih_target(t.capaian_nilai, p.target_nilai)}
                for t in sorted(baris, key=lambda t: (str(t.prodi_id), urut.get(t.tahap.value, 9)))
            ],
        }

    async def isi_tahapan(
        self, pemanggil: Pemanggil, penetapan_id: UUID, tahap_nama: str, prodi_id: UUID | None, data: Any
    ) -> dict[str, Any]:
        tahap = rules.tahap_valid(tahap_nama)
        if tahap is None:
            raise ValidasiGagal(
                "Tahap harus salah satu dari pelaksanaan, evaluasi, pengendalian, peningkatan. Tahap penetapan hanya dapat dibaca."
            )
        p = await self._penetapan_ditetapkan(penetapan_id)
        if p.status != StatusPenetapan.DITETAPKAN:
            raise KonflikStatus("Butir sasaran belum ditetapkan Dekan.")
        if prodi_id is None:
            kandidat = pemanggil.prodi_dari(K, SP)
            if len(kandidat) != 1:
                raise ValidasiGagal("Parameter prodi_id wajib diisi.")
            prodi_id = next(iter(kandidat))
        if not pemanggil.cakupan_tulis().mengizinkan(prodi_id):
            raise AksesDitolak(alasan="di_luar_cakupan_prodi")
        await laporan.wajib_tidak_terkunci(self.session, prodi_id)
        t = (
            await self.session.execute(
                select(TahapanPpepp).where(
                    TahapanPpepp.penetapan_butir_id == penetapan_id,
                    TahapanPpepp.prodi_id == prodi_id,
                    TahapanPpepp.tahap == TahapPpepp(tahap.value),
                )
            )
        ).scalar_one_or_none()
        if t is None:
            raise TidakDitemukan("Tahapan untuk prodi ini tidak ditemukan.")
        if data.row_version != t.row_version:
            raise KonflikVersi(details=[{"row_version": t.row_version, "data": _dict(t)}])
        siklus = await self._siklus(p.siklus_ppepp_id)
        self._wajib_terbuka(siklus)
        async with self.uow:
            for k in ("status", "uraian", "capaian_nilai", "capaian_deskripsi", "temuan", "tindak_lanjut", "tenggat"):
                setattr(t, k, getattr(data, k))
            t.updated_by = pemanggil.id
            try:
                await self.session.flush()
            except StaleDataError as exc:
                raise KonflikVersi() from exc
            await bukti.set_bukti_tahapan(self.session, t.id, data.bukti_id)
            if siklus.status == StatusSiklusPpepp.DITETAPKAN:
                siklus.status = StatusSiklusPpepp.BERJALAN
            await audit.catat(
                self.session,
                "tahapan_ppepp.isi",
                pemanggil=pemanggil,
                entitas="tahapan_ppepp",
                entitas_id=t.id,
                prodi_id=prodi_id,
                detail={"tahap": tahap.value, "status": data.status},
            )
        selisih = rules.selisih_target(t.capaian_nilai, p.target_nilai)
        saran = rules.saran_berikutnya(tahap, t.status, t.temuan, t.tindak_lanjut, selisih)
        return {
            "tahap": tahap.value,
            "status": t.status,
            "capaian_nilai": t.capaian_nilai,
            "selisih_target": selisih,
            "row_version": t.row_version,
            "saran_berikutnya": {"tahap": saran.tahap, "pesan": saran.pesan} if saran else None,
        }

    # ------------------------------------------------------------ rekap (Dekan)
    async def rekap(self, siklus_id: UUID) -> dict[str, Any]:
        siklus = await self._siklus(siklus_id)
        prodi = await referensi.daftar_prodi(self.session)
        penetapan = (
            (
                await self.session.execute(
                    select(PenetapanButir).where(
                        PenetapanButir.siklus_ppepp_id == siklus_id, PenetapanButir.status == StatusPenetapan.DITETAPKAN
                    )
                )
            )
            .scalars()
            .all()
        )
        tahapan = (
            (
                await self.session.execute(
                    select(TahapanPpepp)
                    .join(PenetapanButir, PenetapanButir.id == TahapanPpepp.penetapan_butir_id)
                    .where(PenetapanButir.siklus_ppepp_id == siklus_id)
                )
            )
            .scalars()
            .all()
        )
        lam_butir = await self._peta_lam_butir({p.butir_standar_id for p in penetapan})
        hasil = []
        for pr in prodi:
            tp = [t for t in tahapan if t.prodi_id == pr.id]
            sasaran = [
                p
                for p in penetapan
                if p.prodi_id == pr.id or (p.prodi_id is None and prodi_termasuk(lam_butir.get(p.butir_standar_id), pr.lam_id))
            ]
            butir = []
            for p in sasaran:
                tb = [t for t in tp if t.penetapan_butir_id == p.id]
                evaluasi = next((t for t in tb if t.tahap.value == "evaluasi" and t.capaian_nilai is not None), None)
                peningkatan = next((t for t in tb if t.tahap.value == "peningkatan" and t.capaian_nilai is not None), None)
                capaian = (peningkatan or evaluasi).capaian_nilai if (peningkatan or evaluasi) else None
                butir.append(
                    {
                        "penetapan_id": p.id,
                        "nomor_butir": p.nomor_butir,
                        "target_nilai": p.target_nilai,
                        "capaian_nilai": capaian,
                        "selisih_target": rules.selisih_target(capaian, p.target_nilai),
                        "tahap_selesai": sum(t.status == StatusTahapan.SELESAI for t in tb),
                        "tahap_total": len(tb),
                    }
                )
            hasil.append(
                {
                    "prodi": {"id": pr.id, "kode": pr.kode, "nama": pr.nama},
                    "butir_sasaran": len(sasaran),
                    "tahap_selesai": sum(t.status == StatusTahapan.SELESAI for t in tp),
                    "tahap_total": len(tp),
                    "butir": butir,
                }
            )
        return {"siklus": _dict(siklus), "prodi": hasil}
