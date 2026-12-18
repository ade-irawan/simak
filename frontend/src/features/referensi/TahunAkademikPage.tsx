import { useMemo, useState } from "react";
import { api } from "@/shared/api/client";
import type { Rec } from "@/shared/api/types";
import { useAksi, useApi } from "@/shared/lib/hooks";
import { tanggal } from "@/shared/lib/format";
import { Alert, Button, Card, Empty, ErrorBox, Field, Icon, Modal, Muat, PageHead, Pill, Tabel, type Kolom } from "@/shared/ui";

const INV = ["/tahun-akademik", "/dasbor"];
const POLA_KODE = /^\s*(\d{4})\s*\/\s*(\d{4})\s*$/;

/** '2026/2027' → awal 2026 bila tahun keduanya berurutan; selain itu null. */
function awalTahun(kode: string): number | null {
  const m = POLA_KODE.exec(kode);
  return m && Number(m[2]) === Number(m[1]) + 1 ? Number(m[1]) : null;
}

export function TahunAkademikPage() {
  const q = useApi<Rec[]>("/tahun-akademik");
  const [form, setForm] = useState<{ awal?: Rec } | null>(null);
  const jadikanAktif = useAksi((id: string) => api.patch(`/tahun-akademik/${id}`, { is_aktif: true }), { sukses: "Tahun akademik aktif diganti", invalidate: INV });

  const kolom: Kolom<Rec>[] = [
    { kunci: "kode", judul: "Tahun akademik", render: (t) => <span className="mono">{t.kode}</span> },
    { kunci: "periode", judul: "Periode", render: (t) => <>{tanggal(t.tanggal_mulai)} — {tanggal(t.tanggal_selesai)}</> },
    { kunci: "aktif", judul: "Status", render: (t) => (t.is_aktif ? <Pill warna="lime">Aktif</Pill> : <span className="faint">—</span>) },
    { kunci: "aksi", judul: "", render: (t) => (
      <div className="row" style={{ justifyContent: "flex-end" }}>
        {!t.is_aktif && <Button variant="ghost" size="sm" disabled={jadikanAktif.isPending} onClick={() => jadikanAktif.mutate(t.id)}>Jadikan aktif</Button>}
        <Button variant="ghost" size="icon" title={`Ubah ${t.kode}`} onClick={() => setForm({ awal: t })}><Icon name="edit" size={15} /></Button>
      </div>
    ) },
  ];

  return (
    <div className="stack">
      <PageHead
        judul="Tahun akademik"
        sub="Daftar ini menjadi pilihan tahun di seluruh aplikasi (siklus PPEPP, siklus akreditasi, data inti, dasbor). Tahun akademik dimulai semester ganjil pada September dan berakhir Agustus; semester genap mulai Maret."
        aksi={<Button variant="primary" onClick={() => setForm({})}><Icon name="plus" size={15} /> Tahun akademik baru</Button>}
      />
      {jadikanAktif.error && <ErrorBox error={jadikanAktif.error} />}
      <Muat q={q}>
        {(d) => (d.length ? <Tabel kolom={kolom} baris={d} id={(t) => t.id} /> : <Card><Empty judul="Belum ada tahun akademik" ikon="database">Tambahkan tahun akademik pertama agar dapat dipilih di siklus dan data inti.</Empty></Card>)}
      </Muat>
      {form && <TahunModal awal={form.awal} daftar={q.data ?? []} onTutup={() => setForm(null)} />}
    </div>
  );
}

function TahunModal({ awal, daftar, onTutup }: { awal?: Rec; daftar: Rec[]; onTutup: () => void }) {
  // Tahun baru: usulan kode = tahun setelah yang terakhir ada; tanggal mengikuti aturan 1 September – 31 Agustus.
  const usulan = useMemo(() => {
    const terakhir = Math.max(0, ...daftar.map((t) => awalTahun(t.kode) ?? 0));
    const a = terakhir ? terakhir + 1 : new Date().getFullYear();
    return { kode: `${a}/${a + 1}`, mulai: `${a}-09-01`, selesai: `${a + 1}-08-31` };
  }, [daftar]);
  const [f, setF] = useState({
    kode: awal?.kode ?? usulan.kode,
    tanggal_mulai: awal?.tanggal_mulai ?? usulan.mulai,
    tanggal_selesai: awal?.tanggal_selesai ?? usulan.selesai,
    is_aktif: !!awal?.is_aktif,
  });
  const [tanggalManual, setTanggalManual] = useState(!!awal);
  const a = awalTahun(f.kode);
  const kodeSah = a !== null;
  const tanggalSah = !!f.tanggal_mulai && !!f.tanggal_selesai && f.tanggal_selesai > f.tanggal_mulai;
  const ubahKode = (kode: string) => {
    const t = awalTahun(kode);
    setF((x) => ({ ...x, kode, ...(!tanggalManual && t !== null ? { tanggal_mulai: `${t}-09-01`, tanggal_selesai: `${t + 1}-08-31` } : {}) }));
  };
  const ubahTanggal = (k: "tanggal_mulai" | "tanggal_selesai", v: string) => {
    setTanggalManual(true);
    setF((x) => ({ ...x, [k]: v }));
  };
  const simpan = useAksi(() => (awal ? api.patch(`/tahun-akademik/${awal.id}`, f) : api.post("/tahun-akademik", f)), {
    sukses: awal ? "Tahun akademik disimpan" : "Tahun akademik ditambahkan", invalidate: INV, onSuccess: onTutup,
  });
  const bukanSeptember = tanggalSah && !f.tanggal_mulai.endsWith("-09-01");
  return (
    <Modal judul={awal ? `Ubah tahun akademik ${awal.kode}` : "Tahun akademik baru"} onTutup={onTutup} footer={<><Button variant="ghost" onClick={onTutup}>Batal</Button><Button disabled={!kodeSah || !tanggalSah || simpan.isPending} onClick={() => simpan.mutate()}>{simpan.isPending && <span className="spinner" />} Simpan</Button></>}>
      <div className="form-grid">
        <Field label="Kode" wajib span2 galat={f.kode && !kodeSah ? "Berbentuk AAAA/AAAA+1, mis. 2026/2027." : undefined}>
          <input value={f.kode} onChange={(e) => ubahKode(e.target.value)} placeholder="2026/2027" autoComplete="off" />
        </Field>
        <Field label="Mulai (semester ganjil)" wajib><input type="date" value={f.tanggal_mulai} onChange={(e) => ubahTanggal("tanggal_mulai", e.target.value)} /></Field>
        <Field label="Selesai" wajib galat={f.tanggal_mulai && f.tanggal_selesai && !tanggalSah ? "Harus setelah tanggal mulai." : undefined}>
          <input type="date" value={f.tanggal_selesai} onChange={(e) => ubahTanggal("tanggal_selesai", e.target.value)} />
        </Field>
      </div>
      {bukanSeptember && <div style={{ marginTop: "0.8rem" }}><Alert jenis="info">Tahun akademik biasanya dimulai 1 September (semester ganjil) dan berakhir 31 Agustus. Pastikan tanggal ini memang yang dimaksud.</Alert></div>}
      <label className="row" style={{ gap: "0.5rem", marginTop: "1rem", alignItems: "center" }}>
        <input type="checkbox" checked={f.is_aktif} onChange={(e) => setF({ ...f, is_aktif: e.target.checked })} />
        <span>Jadikan tahun akademik aktif (yang aktif sebelumnya otomatis nonaktif)</span>
      </label>
      {simpan.error && <div style={{ marginTop: "0.8rem" }}><ErrorBox error={simpan.error} /></div>}
    </Modal>
  );
}
