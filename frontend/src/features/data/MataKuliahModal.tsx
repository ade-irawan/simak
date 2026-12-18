import { useState } from "react";
import { api, ApiError } from "@/shared/api/client";
import type { Rec } from "@/shared/api/types";
import { useAksi, useApi } from "@/shared/lib/hooks";
import { angka } from "@/shared/lib/format";
import { Alert, Button, ErrorBox, Field, FormFields, Icon, Konfirmasi, Modal, Muat, Pill, Tabel, TombolTemplat, keMuatan, validasiWajib, type DefField, type Kolom } from "@/shared/ui";

const INV = ["/kurikulum", "/dasbor", "/butir-siklus", "/siklus"];

const DEF: DefField[] = [
  { nama: "kode", label: "Kode", wajib: true },
  { nama: "nama", label: "Nama mata kuliah", wajib: true },
  { nama: "sks", label: "SKS", jenis: "angka", wajib: true, langkah: "0.5", min: 0.5 },
  { nama: "semester", label: "Semester", jenis: "angka", langkah: "1", min: 1, max: 14, bantuan: "Kosongkan bila belum ditentukan." },
  { nama: "jenis", label: "Jenis", jenis: "pilihan", pilihan: [{ nilai: "wajib", label: "Wajib" }, { nilai: "pilihan", label: "Pilihan" }] },
  { nama: "ada_rps", label: "RPS sudah tersedia", jenis: "centang", bantuan: "Rencana pembelajaran semester." },
];

/** Mata kuliah satu kurikulum: sumber angka grafik pemantauan (total SKS, beban per semester, jenis, kelengkapan RPS). */
export function MataKuliahModal({ kurikulum, tulis, bisaImpor, bisaHapus, onTutup }: { kurikulum: Rec; tulis: boolean; bisaImpor: boolean; bisaHapus: boolean; onTutup: () => void }) {
  const dasar = `/kurikulum/${kurikulum.id}/mata-kuliah`;
  const daftar = useApi<Rec[]>(dasar);
  const [form, setForm] = useState<{ awal: Rec | null } | null>(null);
  const [impor, setImpor] = useState(false);
  const [hapus, setHapus] = useState<Rec | null>(null);
  const hapusAksi = useAksi((id: string) => api.del(`/mata-kuliah/${id}`), { sukses: "Mata kuliah dihapus", invalidate: INV, onSuccess: () => setHapus(null) });

  const kolom: Kolom<Rec>[] = [
    { kunci: "kode", judul: "Kode", render: (r) => <span className="mono">{r.kode}</span> },
    { kunci: "nama", judul: "Mata kuliah", render: (r) => r.nama },
    { kunci: "sks", judul: "SKS", num: true, render: (r) => angka(r.sks, 1) },
    { kunci: "smt", judul: "Smt", num: true, render: (r) => r.semester ?? "—" },
    { kunci: "jenis", judul: "Jenis", render: (r) => (r.jenis === "pilihan" ? "Pilihan" : "Wajib") },
    { kunci: "rps", judul: "RPS", render: (r) => (r.ada_rps ? <Pill warna="lime">Ada</Pill> : <Pill warna="amber">Belum</Pill>) },
    ...(tulis ? [{
      kunci: "aksi", judul: "", render: (r: Rec) => (
        <div className="row" style={{ justifyContent: "flex-end", gap: "0.25rem" }}>
          <Button variant="ghost" size="icon" title="Ubah" onClick={() => setForm({ awal: r })}><Icon name="edit" size={15} /></Button>
          {bisaHapus && <Button variant="danger" size="icon" title="Hapus" onClick={() => setHapus(r)}><Icon name="trash" size={15} /></Button>}
        </div>
      ),
    }] : []),
  ];

  const baris = daftar.data ?? [];
  const sks = baris.reduce((t, r) => t + Number(r.sks), 0);
  const rps = baris.filter((r) => r.ada_rps).length;

  return (
    <Modal judul={`Mata kuliah — ${kurikulum.nama}`} onTutup={onTutup} lebar footer={<Button variant="ghost" onClick={onTutup}>Tutup</Button>}>
      <div className="stack">
        <div className="row row--between">
          <span className="muted">
            {baris.length} mata kuliah · {angka(sks, 1)} SKS · RPS {baris.length ? Math.round((rps * 100) / baris.length) : 0}% lengkap
          </span>
          {tulis && !form && (
            <div className="row">
              {bisaImpor && <Button variant="ghost" onClick={() => setImpor(true)}><Icon name="upload" size={15} /> Impor CSV/XLSX</Button>}
              <Button onClick={() => setForm({ awal: null })}><Icon name="plus" size={16} /> Tambah mata kuliah</Button>
            </div>
          )}
        </div>
        {form && <FormMk dasar={dasar} awal={form.awal} onSelesai={() => setForm(null)} />}
        <Muat q={daftar}>
          {(d) => <Tabel kolom={kolom} baris={d} id={(r) => r.id} kosong={tulis ? "Belum ada mata kuliah. Tambahkan satu per satu atau impor dari berkas." : "Belum ada mata kuliah."} />}
        </Muat>
      </div>
      {impor && <ImporMk dasar={dasar} onTutup={() => setImpor(false)} />}
      {hapus && (
        <Konfirmasi judul="Hapus mata kuliah?" bahaya labelYa="Hapus" memproses={hapusAksi.isPending} onBatal={() => setHapus(null)} onYa={() => hapusAksi.mutate(hapus.id)}
          pesan={<span><strong>{hapus.kode}</strong> — {hapus.nama} dihapus dari kurikulum ini. Tindakan dicatat di log audit.</span>} />
      )}
    </Modal>
  );
}

function FormMk({ dasar, awal, onSelesai }: { dasar: string; awal: Rec | null; onSelesai: () => void }) {
  const edit = !!awal;
  const [nilai, setNilai] = useState<Rec>(() => (awal ? { ...awal } : { jenis: "wajib", ada_rps: false }));
  const [galat, setGalat] = useState<Record<string, string>>({});
  const simpan = useAksi(
    () => {
      const m = keMuatan(DEF, nilai);
      const badan = { kode: m.kode, nama: m.nama, sks: m.sks, semester: m.semester, jenis: m.jenis ?? "wajib", ada_rps: m.ada_rps };
      return edit ? api.patch(`/mata-kuliah/${awal!.id}`, badan) : api.post(dasar, badan);
    },
    { sukses: edit ? "Mata kuliah diperbarui" : "Mata kuliah ditambahkan", invalidate: INV, onSuccess: onSelesai, diam: true },
  );
  const kirim = () => {
    const g = validasiWajib(DEF, nilai);
    setGalat(g);
    if (Object.keys(g).length) return;
    simpan.mutate(undefined, {
      onError: (e) => {
        if (e instanceof ApiError && e.code === "VALIDASI_GAGAL") {
          const peta: Record<string, string> = {};
          e.details.forEach((d) => d.kolom && (peta[String(d.kolom).split(".")[0]] = String(d.pesan)));
          setGalat(peta);
        }
      },
    });
  };
  return (
    <div className="card" style={{ padding: "1rem" }}>
      <strong>{edit ? "Ubah mata kuliah" : "Mata kuliah baru"}</strong>
      <div style={{ margin: "0.75rem 0" }}><FormFields def={DEF} nilai={nilai} onUbah={(n, v) => setNilai((x) => ({ ...x, [n]: v }))} galat={galat} /></div>
      {simpan.error && !Object.keys(galat).length && <ErrorBox error={simpan.error} />}
      <div className="row" style={{ justifyContent: "flex-end", marginTop: "0.75rem" }}>
        <Button variant="ghost" onClick={onSelesai}>Batal</Button>
        <Button onClick={kirim} disabled={simpan.isPending}>{simpan.isPending && <span className="spinner" />} Simpan</Button>
      </div>
    </div>
  );
}

function ImporMk({ dasar, onTutup }: { dasar: string; onTutup: () => void }) {
  const [berkas, setBerkas] = useState<File | null>(null);
  const [atomik, setAtomik] = useState(false);
  const unggah = useAksi(() => {
    const f = new FormData();
    f.append("berkas", berkas!);
    return api.upload(`${dasar}/impor`, f, { atomik });
  }, { invalidate: INV, diam: true });
  const hasil = unggah.data;
  return (
    <Modal judul="Impor mata kuliah" onTutup={onTutup} lebar footer={<><Button variant="ghost" onClick={onTutup}>Tutup</Button><Button disabled={!berkas || unggah.isPending} onClick={() => unggah.mutate()}>{unggah.isPending && <span className="spinner" />} Impor</Button></>}>
      <Alert jenis="info" judul="Mulai dari templat">
        Unduh templat, isi mulai baris 2, lalu unggah kembali. Kolom: <span className="mono">kode, nama, sks, semester, jenis, ada_rps</span>. Kode yang sudah ada pada kurikulum ini dilaporkan sebagai baris bermasalah.
        <div style={{ margin: "0.6rem 0" }}><TombolTemplat path={`${dasar}/impor/templat`} namaDasar="templat-impor-mata-kuliah" /></div>
      </Alert>
      <div style={{ margin: "1rem 0" }}>
        <Field label="Berkas"><input type="file" accept=".csv,.xlsx" onChange={(e) => setBerkas(e.target.files?.[0] ?? null)} /></Field>
        <label className="check"><input type="checkbox" checked={atomik} onChange={(e) => setAtomik(e.target.checked)} /> Batalkan semuanya bila ada baris bermasalah</label>
      </div>
      {unggah.error && <ErrorBox error={unggah.error} />}
      {hasil && (
        <div className="stack">
          <Alert jenis={hasil.baris_gagal.length ? "warn" : "ok"} judul={hasil.status === "dibatalkan" ? "Impor dibatalkan" : `${hasil.baris_berhasil} mata kuliah berhasil`}>
            {hasil.baris_gagal.length ? `${hasil.baris_gagal.length} baris bermasalah dilaporkan dengan nomornya${hasil.status === "selesai" ? "; baris yang sah tetap tersimpan." : "."}` : "Semua baris sah."}
          </Alert>
          {hasil.baris_gagal.length > 0 && <div className="table-wrap"><table className="table"><thead><tr><th>Baris</th><th>Kolom</th><th>Masalah</th></tr></thead><tbody>{hasil.baris_gagal.map((g: Rec, i: number) => <tr key={i}><td>{g.baris}</td><td>{g.kolom}</td><td>{g.pesan}</td></tr>)}</tbody></table></div>}
        </div>
      )}
    </Modal>
  );
}
