import { Fragment, useMemo, useState } from "react";
import { api } from "@/shared/api/client";
import type { Rec } from "@/shared/api/types";
import { useAuth } from "@/shared/auth/AuthProvider";
import { useAksi, useApi } from "@/shared/lib/hooks";
import { tanggal } from "@/shared/lib/format";
import { Alert, Button, Card, Empty, ErrorBox, Field, FormFields, Icon, keMuatan, Modal, Muat, Pill, TombolTemplat, validasiWajib, type DefField } from "@/shared/ui";

const INV = ["/standar-spm", "/butir-standar", "/siklus-ppepp", "/penetapan", "/dasbor"];

/* ------------------------------------------------------------------ tahun target */
export const tahunSah = (t: string) => {
  const m = /^(\d{4})\/(\d{4})$/.exec(t.trim());
  return !!m && Number(m[2]) === Number(m[1]) + 1;
};

export function rentangTahun(awal: string, jumlah = 5): string[] {
  const a = Number(awal.split("/")[0]);
  return Array.from({ length: jumlah }, (_, i) => `${a + i}/${a + i + 1}`);
}

function tahunBerjalan(): string {
  const d = new Date();
  const a = d.getMonth() >= 8 ? d.getFullYear() : d.getFullYear() - 1; // September = awal tahun akademik (semester ganjil)
  return `${a}/${a + 1}`;
}

/** Semua tahun target yang dipakai katalog (urut); bila katalog kosong, lima tahun akademik dari tahun berjalan. */
export function tahunKatalog(standar: Rec[]): string[] {
  const s = new Set<string>();
  standar.forEach((st) => st.butir.forEach((b: Rec) => b.luaran.forEach((lu: Rec) => Object.keys(lu.target ?? {}).forEach((t) => s.add(t)))));
  return s.size ? [...s].sort() : rentangTahun(tahunBerjalan());
}

const satuBaris = (t: string) => t.replace(/\s*\n\s*/g, " ").trim();

/** Bahan prefill penetapan: jenis luaran & target tahun siklus, dipadatkan jadi satu baris. */
export function ringkasLuaran(butir: Rec): string {
  return (butir.luaran ?? []).map((l: Rec) => satuBaris(l.jenis_luaran)).join("; ");
}

export function ringkasTarget(butir: Rec, tahun?: string): string {
  const l: Rec[] = butir.luaran ?? [];
  const nilai = l.map((x) => satuBaris((tahun ? x.target?.[tahun] : "") ?? ""));
  if (l.length === 1) return nilai[0];
  return nilai.map((n, i) => (n ? `${i + 1}) ${n}` : "")).filter(Boolean).join("; ");
}

/* ------------------------------------------------------------------ bagian kecil */
function TeksPanjang({ teks, batas = 300 }: { teks?: string | null; batas?: number }) {
  const [buka, setBuka] = useState(false);
  if (!teks) return <span className="faint">—</span>;
  const panjang = teks.length > batas || teks.split("\n").length > 6;
  return (
    <div>
      <div className={`teks-panjang${panjang && !buka ? " is-ringkas" : ""}`}>{teks}</div>
      {panjang && <button type="button" className="btn-tautan" onClick={() => setBuka(!buka)}>{buka ? "Ringkas" : "Selengkapnya"}</button>}
    </div>
  );
}

function Cakupan({ butir }: { butir: Rec }) {
  return butir.lam ? <Pill warna="amber">Prodi {butir.lam.kode}</Pill> : <Pill warna="lime">Semua prodi</Pill>;
}

/* ------------------------------------------------------------------ tab katalog */
export function KatalogTab() {
  const { punya } = useAuth();
  const sf = punya("staf_fakultas");
  const q = useApi<Rec[]>("/standar-spm");
  const lam = useApi<Rec[]>("/lam");
  const [standarBaru, setStandarBaru] = useState(false);
  const [ubahStandar, setUbahStandar] = useState<Rec | null>(null);
  const [butirModal, setButirModal] = useState<{ standar: Rec | null; awal?: Rec } | null>(null);
  const [impor, setImpor] = useState(false);
  const [hapus, setHapus] = useState(false);
  const [cari, setCari] = useState("");
  const [kelompok, setKelompok] = useState("");
  const [cakupan, setCakupan] = useState("");
  const [pilih, setPilih] = useState<Set<string>>(new Set());
  const validasi = useAksi((id: string) => api.post(`/standar-spm/${id}/validasi`), { sukses: "Standar divalidasi", invalidate: INV });

  const lamOpsi = useMemo(
    () => (lam.data ?? []).map((l) => ({ id: l.id as string, kode: l.kode as string, prodi: (l.prodi as Rec[]).map((p) => p.nama as string) })).sort((a, b) => a.kode.localeCompare(b.kode)),
    [lam.data],
  );

  const data = q.data ?? [];
  const tahun = useMemo(() => tahunKatalog(data), [data]);
  const semuaKelompok = useMemo(() => {
    const s = new Set<string>();
    data.forEach((st) => st.butir.forEach((b: Rec) => b.kelompok && s.add(b.kelompok as string)));
    return [...s].sort();
  }, [data]);

  const cocok = (b: Rec) => {
    if (kelompok && (b.kelompok ?? "") !== kelompok) return false;
    if (cakupan === "semua" && b.lam) return false;
    if (cakupan && cakupan !== "semua" && b.lam?.kode !== cakupan) return false;
    if (!cari.trim()) return true;
    const k = cari.trim().toLowerCase();
    return [b.nomor, b.pernyataan, b.referensi, b.status_indikator, ...b.luaran.map((l: Rec) => l.jenis_luaran)].some((x) => (x ?? "").toLowerCase().includes(k));
  };
  const tampil: Record<string, Rec[]> = Object.fromEntries(data.map((s) => [s.id, s.butir.filter(cocok)]));
  const idTampil = new Set(Object.values(tampil).flatMap((l) => l.map((b) => b.id)));
  const terpilih = data.flatMap((s) => tampil[s.id].filter((b) => pilih.has(b.id)).map((b) => ({ ...b, standar_kode: s.kode })));
  const setPilihan = (ids: string[], nyala: boolean) => setPilih((p) => { const n = new Set(p); ids.forEach((i) => (nyala ? n.add(i) : n.delete(i))); return n; });
  const totalButir = data.reduce((n, s) => n + s.butir.length, 0);

  return (
    <div className="stack">
      <div className="toolbar" style={{ flexWrap: "wrap" }}>
        <input className="input" type="search" placeholder="Cari nomor, pernyataan, luaran, referensi…" value={cari} onChange={(e) => setCari(e.target.value)} style={{ minWidth: 280 }} aria-label="Cari butir" />
        <select className="input" value={kelompok} onChange={(e) => setKelompok(e.target.value)} aria-label="Kelompok">
          <option value="">Semua kelompok</option>
          {semuaKelompok.map((k) => <option key={k} value={k}>{k}</option>)}
        </select>
        <select className="input" value={cakupan} onChange={(e) => setCakupan(e.target.value)} aria-label="Cakupan prodi">
          <option value="">Semua cakupan</option>
          <option value="semua">Berlaku untuk semua prodi</option>
          {lamOpsi.map((l) => <option key={l.id} value={l.kode}>Prodi {l.kode}</option>)}
        </select>
        <span className="spacer" />
        {sf && <Button variant="ghost" onClick={() => setImpor(true)}><Icon name="upload" size={15} /> Impor</Button>}
        {sf && <Button variant="ghost" onClick={() => setStandarBaru(true)}><Icon name="plus" size={15} /> Standar baru</Button>}
        {sf && <Button disabled={data.length === 0} onClick={() => setButirModal({ standar: null })}><Icon name="plus" size={15} /> Tambah butir</Button>}
      </div>
      <Alert jenis="info">
        {sf
          ? <>Katalog dikelola Staf Admin Fakultas dari dokumen Satuan Penjaminan Mutu dan divalidasi Dekan. Tambah atau ubah butir satu per satu dengan tombol <b>Tambah butir</b> dan <b>Ubah</b>, atau massal lewat <b>Impor</b>. Mengubah katalog mencabut validasinya.</>
          : <>Pernyataan isi standar ini dapat dibaca semua pengguna. Katalog dikelola Staf Admin Fakultas dan divalidasi Dekan.</>}
        {" "}Butir <b>Prodi LAM…</b> hanya berlaku bagi prodi yang memakai LAM itu (satu prodi memakai satu LAM); butir <b>Semua prodi</b> berlaku bagi seluruh prodi.
      </Alert>
      {sf && terpilih.length > 0 && (
        <div className="row row--between" style={{ padding: "0.6rem 1rem", border: "1px solid var(--line)", borderRadius: 12, background: "var(--wash-1)" }}>
          <span><b>{terpilih.length}</b> butir dipilih</span>
          <span className="row" style={{ gap: "0.4rem" }}>
            <Button variant="ghost" size="sm" onClick={() => setPilih(new Set())}>Kosongkan pilihan</Button>
            <Button variant="danger" size="sm" onClick={() => setHapus(true)}><Icon name="trash" size={14} /> Hapus terpilih</Button>
          </span>
        </div>
      )}
      {sf && terpilih.length === 0 && idTampil.size > 0 && (
        <div className="row" style={{ gap: "0.6rem" }}>
          <Button variant="ghost" size="sm" onClick={() => setPilihan([...idTampil], true)}>Pilih semua yang tampil ({idTampil.size})</Button>
          {idTampil.size < totalButir && <span className="muted">dari {totalButir} butir</span>}
        </div>
      )}
      <Muat q={q}>
        {() => data.length === 0 ? (
          <Card><Empty judul="Katalog masih kosong" ikon="book">{sf ? "Impor dari berkas rekap standar atau tambahkan standar baru." : "Menunggu Staf Admin Fakultas mengisi katalog."}</Empty></Card>
        ) : (
          <div className="stack">
            {data.map((s) => {
              const butir = tampil[s.id];
              return (
                <Card key={s.id} judul={<>{s.kode} — {s.nama}</>} sub={`${s.kategori ?? "—"} · ${s.dokumen_sumber ?? "dokumen sumber belum dicatat"} · ${s.butir.length} butir`} aksi={
                  <>
                    {s.divalidasi_pada ? <Pill warna="lime" dot>Divalidasi {tanggal(s.divalidasi_pada)}</Pill> : <Pill warna="amber" dot>Belum divalidasi</Pill>}
                    {punya("dekan") && !s.divalidasi_pada && <Button size="sm" variant="lime" onClick={() => validasi.mutate(s.id)}>Validasi</Button>}
                    {sf && <Button size="sm" variant="ghost" onClick={() => setUbahStandar(s)}><Icon name="edit" size={14} /> Standar</Button>}
                    {sf && <Button size="sm" variant="ghost" onClick={() => setButirModal({ standar: s })}><Icon name="plus" size={14} /> Butir</Button>}
                  </>
                }>
                  {s.butir.length === 0 ? <div className="muted">Belum ada butir.</div> : butir.length === 0 ? <div className="muted">Tidak ada butir yang cocok dengan penyaring.</div> : (
                    <TabelButir butir={butir} tahun={tahun} bisaUbah={sf} pilih={pilih} onPilih={setPilihan} onUbah={(b) => setButirModal({ standar: s, awal: b })} lamOpsi={lamOpsi} />
                  )}
                </Card>
              );
            })}
          </div>
        )}
      </Muat>
      {validasi.error && <ErrorBox error={validasi.error} />}
      {standarBaru && <StandarModal onTutup={() => setStandarBaru(false)} />}
      {ubahStandar && <StandarModal awal={ubahStandar} onTutup={() => setUbahStandar(null)} />}
      {butirModal && <ButirModal standar={butirModal.standar} daftarStandar={data} awal={butirModal.awal} tahun={tahun} lamOpsi={lamOpsi} kelompokAda={semuaKelompok} onTutup={() => setButirModal(null)} />}
      {impor && <ImporModal onTutup={() => setImpor(false)} />}
      {hapus && <HapusModal butir={terpilih} onTutup={() => setHapus(false)} onSelesai={() => setPilih(new Set())} />}
    </div>
  );
}

/* ------------------------------------------------------------------ tabel (mengikuti susunan rekap standar) */
function TabelButir({ butir, tahun, bisaUbah, pilih, onPilih, onUbah, lamOpsi }: {
  butir: Rec[]; tahun: string[]; bisaUbah: boolean; pilih: Set<string>; onPilih: (ids: string[], nyala: boolean) => void; onUbah: (b: Rec) => void;
  lamOpsi: { id: string; kode: string; prodi: string[] }[];
}) {
  const kelompok = useMemo(() => {
    const m = new Map<string, Rec[]>();
    butir.forEach((b) => m.set(b.kelompok ?? "", [...(m.get(b.kelompok ?? "") ?? []), b]));
    return [...m.entries()];
  }, [butir]);
  const adaKelompok = kelompok.some(([k]) => k);
  const semuaDipilih = butir.length > 0 && butir.every((b) => pilih.has(b.id));
  const lebar = (bisaUbah ? 1 : 0) + 3 + tahun.length + 4;
  const ringkasCakupan = (items: Rec[]) => {
    const lam = new Set(items.map((b) => b.lam?.kode ?? ""));
    if (lam.size === 1) {
      const kode = [...lam][0];
      if (!kode) return "Berlaku untuk semua prodi";
      const l = lamOpsi.find((x) => x.kode === kode);
      return `Prodi ${kode}${l ? `: ${l.prodi.join(", ")}` : ""}`;
    }
    return "Cakupan beragam";
  };
  return (
    <div className="table-wrap">
      <table className="table katalog-table">
        <thead>
          <tr>
            {bisaUbah && <th className="centang" rowSpan={tahun.length ? 2 : 1}><input type="checkbox" aria-label="Pilih semua butir pada standar ini" checked={semuaDipilih} onChange={(e) => onPilih(butir.map((b) => b.id), e.target.checked)} /></th>}
            <th rowSpan={tahun.length ? 2 : 1}>Butir standar</th>
            <th rowSpan={tahun.length ? 2 : 1}>Pernyataan isi standar</th>
            <th rowSpan={tahun.length ? 2 : 1}>Jenis luaran</th>
            {tahun.length > 0 && <th colSpan={tahun.length} style={{ textAlign: "center" }}>Target capaian</th>}
            <th rowSpan={tahun.length ? 2 : 1}>Referensi</th>
            <th rowSpan={tahun.length ? 2 : 1}>Status indikator kinerja</th>
            <th rowSpan={tahun.length ? 2 : 1}>Cakupan</th>
            {bisaUbah && <th rowSpan={tahun.length ? 2 : 1} />}
          </tr>
          {tahun.length > 0 && <tr>{tahun.map((t) => <th key={t}>{t}</th>)}</tr>}
        </thead>
        <tbody>
          {kelompok.map(([nama, items]) => (
            <Fragment key={nama || "-"}>
              {adaKelompok && <tr className="kelompok-row"><td colSpan={lebar}>{nama || "Tanpa kelompok"} <span className="muted" style={{ fontWeight: 400 }}>· {ringkasCakupan(items)} · {items.length} butir</span></td></tr>}
              {items.map((b) => {
                const baris: Rec[] = b.luaran.length ? b.luaran : [null];
                return baris.map((lu, i) => (
                  <tr key={`${b.id}-${i}`} className={i < baris.length - 1 ? "sub-luaran" : ""}>
                    {i === 0 && bisaUbah && <td className="centang" rowSpan={baris.length}><input type="checkbox" aria-label={`Pilih ${b.nomor}`} checked={pilih.has(b.id)} onChange={(e) => onPilih([b.id], e.target.checked)} /></td>}
                    {i === 0 && <td rowSpan={baris.length}><span className="butir-code">{b.nomor}</span>{!b.is_aktif && <div><Pill>Nonaktif</Pill></div>}</td>}
                    {i === 0 && <td className="pernyataan" rowSpan={baris.length}><div className="teks-panjang">{b.pernyataan}</div></td>}
                    <td className="luaran">{lu ? <TeksPanjang teks={lu.jenis_luaran} /> : <span className="faint">—</span>}</td>
                    {tahun.map((t) => <td key={t} className="target">{lu?.target?.[t] ?? <span className="faint">—</span>}</td>)}
                    {i === 0 && <td className="referensi" rowSpan={baris.length}><TeksPanjang teks={b.referensi} /></td>}
                    {i === 0 && <td rowSpan={baris.length}>{b.status_indikator ? <Pill warna="blue">{b.status_indikator}</Pill> : <span className="faint">—</span>}</td>}
                    {i === 0 && <td rowSpan={baris.length}><Cakupan butir={b} /></td>}
                    {i === 0 && bisaUbah && <td rowSpan={baris.length}><Button variant="ghost" size="sm" title={`Ubah butir ${b.nomor}`} onClick={() => onUbah(b)}><Icon name="edit" size={14} /> Ubah</Button></td>}
                  </tr>
                ));
              })}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ------------------------------------------------------------------ standar */
const DEF_STANDAR: DefField[] = [
  { nama: "kode", label: "Kode", wajib: true }, { nama: "nama", label: "Nama standar", wajib: true }, { nama: "kategori", label: "Kategori" }, { nama: "versi", label: "Versi" },
  { nama: "dokumen_sumber", label: "Dokumen sumber (SPM)", span2: true },
];

function StandarModal({ awal, onTutup }: { awal?: Rec; onTutup: () => void }) {
  const def = awal ? DEF_STANDAR.filter((d) => d.nama !== "kode") : DEF_STANDAR;
  const [n, setN] = useState<Rec>(awal ? { ...awal } : {});
  const [g, setG] = useState<Record<string, string>>({});
  const simpan = useAksi(() => {
    const semua = keMuatan(def, n);
    const badan = Object.fromEntries(def.map((d) => [d.nama, semua[d.nama]])); // tanpa id/butir/validasi bawaan data lama
    return awal ? api.patch(`/standar-spm/${awal.id}`, badan) : api.post("/standar-spm", badan);
  }, { sukses: awal ? "Standar diubah (validasi Dekan dicabut)" : "Standar dibuat", invalidate: INV, onSuccess: onTutup });
  return (
    <Modal judul={awal ? `Ubah standar ${awal.kode}` : "Standar SPM baru"} onTutup={onTutup} footer={<><Button variant="ghost" onClick={onTutup}>Batal</Button><Button disabled={simpan.isPending} onClick={() => { const e = validasiWajib(def, n); setG(e); if (!Object.keys(e).length) simpan.mutate(); }}>Simpan</Button></>}>
      <FormFields def={def} nilai={n} onUbah={(k, v) => setN({ ...n, [k]: v })} galat={g} />
      {simpan.error && <ErrorBox error={simpan.error} />}
    </Modal>
  );
}

/* ------------------------------------------------------------------ butir: tambah / ubah semua kolom */
interface LuaranForm { jenis_luaran: string; target: Record<string, string> }

function ButirModal({ standar, daftarStandar, awal, tahun, lamOpsi, kelompokAda, onTutup }: {
  standar: Rec | null; daftarStandar: Rec[]; awal?: Rec; tahun: string[]; lamOpsi: { id: string; kode: string; prodi: string[] }[]; kelompokAda: string[]; onTutup: () => void;
}) {
  const edit = !!awal;
  const [standarId, setStandarId] = useState<string>(standar?.id ?? daftarStandar[0]?.id ?? "");
  const standarDipilih = daftarStandar.find((x) => x.id === standarId) ?? standar;
  const [f, setF] = useState<Rec>({
    nomor: awal?.nomor ?? "", pernyataan: awal?.pernyataan ?? "", kelompok: awal?.kelompok ?? "", lam_id: awal?.lam?.id ?? "",
    referensi: awal?.referensi ?? "", status_indikator: awal?.status_indikator ?? "", is_aktif: awal?.is_aktif ?? true,
  });
  const awalLuaran: LuaranForm[] = awal?.luaran?.length ? awal.luaran.map((l: Rec) => ({ jenis_luaran: l.jenis_luaran, target: { ...l.target } })) : [{ jenis_luaran: "", target: {} }];
  const [luaran, setLuaran] = useState<LuaranForm[]>(awalLuaran);
  const [kolomTahun, setKolomTahun] = useState<string[]>(() => [...new Set([...tahun, ...awalLuaran.flatMap((l) => Object.keys(l.target))])].sort());
  const [tahunBaru, setTahunBaru] = useState("");
  const [galat, setGalat] = useState<Record<string, string>>({});
  const set = (k: string, v: any) => setF((x) => ({ ...x, [k]: v }));
  const ubahLuaran = (i: number, p: Partial<LuaranForm>) => setLuaran((l) => l.map((x, j) => (j === i ? { ...x, ...p } : x)));
  const tambahTahun = () => {
    const t = tahunBaru.trim();
    if (!tahunSah(t)) return setGalat({ ...galat, tahun: "Format tahun akademik AAAA/AAAA+1, mis. 2031/2032." });
    setKolomTahun([...new Set([...kolomTahun, t])].sort());
    setTahunBaru("");
    setGalat({ ...galat, tahun: "" });
  };
  const simpan = useAksi(() => {
    const badan = {
      nomor: f.nomor.trim(), pernyataan: f.pernyataan, kelompok: f.kelompok.trim() || null, lam_id: f.lam_id || null,
      referensi: f.referensi.trim() || null, status_indikator: f.status_indikator.trim() || null, is_aktif: f.is_aktif,
      luaran: luaran.filter((l) => l.jenis_luaran.trim()).map((l) => ({ jenis_luaran: l.jenis_luaran, target: Object.fromEntries(Object.entries(l.target).filter(([, v]) => v.trim())) })),
    };
    return edit ? api.patch(`/butir-standar/${awal!.id}`, badan) : api.post(`/standar-spm/${standarId}/butir`, badan);
  }, { sukses: edit ? "Butir diubah (validasi Dekan dicabut)" : "Butir ditambahkan", invalidate: INV, onSuccess: onTutup });
  const kirim = () => {
    const e: Record<string, string> = {};
    if (!f.nomor.trim()) e.nomor = "Nomor butir wajib diisi.";
    if (f.pernyataan.trim().length < 3) e.pernyataan = "Pernyataan wajib diisi.";
    if (luaran.some((l) => !l.jenis_luaran.trim() && Object.values(l.target).some((v) => v.trim()))) e.luaran = "Ada target tanpa jenis luaran.";
    setGalat(e);
    if (!Object.keys(e).length) simpan.mutate();
  };
  return (
    <Modal judul={edit ? `Ubah butir ${awal!.nomor}` : "Tambah butir standar"} onTutup={onTutup} lebar footer={<><Button variant="ghost" onClick={onTutup}>Batal</Button><Button disabled={simpan.isPending} onClick={kirim}>Simpan</Button></>}>
      <div className="form-grid">
        {edit
          ? <Field label="Standar" span2><input value={`${standarDipilih?.kode ?? ""} — ${standarDipilih?.nama ?? ""}`} disabled readOnly /></Field>
          : <Field label="Standar" wajib span2 bantuan="Butir ditambahkan ke standar ini. Standar baru dapat dibuat dengan tombol Standar baru."><select value={standarId} onChange={(e) => setStandarId(e.target.value)}>{daftarStandar.map((x) => <option key={x.id} value={x.id}>{x.kode} — {x.nama}</option>)}</select></Field>}
        <Field label="Nomor butir" wajib galat={galat.nomor}><input value={f.nomor} onChange={(e) => set("nomor", e.target.value)} placeholder="A.01.02b" /></Field>
        <Field label="Kelompok" bantuan="Subkelompok dalam standar, mis. nama lembar rekap."><input list="daftar-kelompok" value={f.kelompok} onChange={(e) => set("kelompok", e.target.value)} /><datalist id="daftar-kelompok">{kelompokAda.map((k) => <option key={k} value={k} />)}</datalist></Field>
        <Field label="Pernyataan isi standar" wajib span2 galat={galat.pernyataan}><textarea rows={6} value={f.pernyataan} onChange={(e) => set("pernyataan", e.target.value)} /></Field>
        <Field label="Cakupan prodi" bantuan="Satu prodi memakai satu LAM. Butir ber-LAM tidak muncul pada prodi LAM lain. Terkunci bila butir sudah dipakai pada penetapan PPEPP.">
          <select value={f.lam_id} onChange={(e) => set("lam_id", e.target.value)}>
            <option value="">Semua prodi</option>
            {lamOpsi.map((l) => <option key={l.id} value={l.id}>Prodi {l.kode} — {l.prodi.join(", ")}</option>)}
          </select>
        </Field>
        <Field label="Status indikator kinerja" bantuan="Mis. IKU, IKT, atau IKU 1."><input list="daftar-status" value={f.status_indikator} onChange={(e) => set("status_indikator", e.target.value)} /><datalist id="daftar-status"><option value="IKU" /><option value="IKT" /></datalist></Field>
        <Field label="Referensi" span2><textarea rows={3} value={f.referensi} onChange={(e) => set("referensi", e.target.value)} /></Field>
        <label className="check span-2"><input type="checkbox" checked={f.is_aktif} onChange={(e) => set("is_aktif", e.target.checked)} /> Butir aktif (butir nonaktif tidak dapat dipilih pada penetapan PPEPP)</label>
      </div>

      <div className="row row--between" style={{ margin: "1.2rem 0 0.6rem" }}>
        <b>Jenis luaran & target capaian</b>
        <span className="row" style={{ gap: "0.4rem" }}>
          <input className="input" placeholder="2031/2032" value={tahunBaru} onChange={(e) => setTahunBaru(e.target.value)} style={{ width: 110 }} aria-label="Tahun target baru" />
          <Button variant="ghost" size="sm" onClick={tambahTahun}><Icon name="plus" size={14} /> Tahun</Button>
        </span>
      </div>
      {galat.tahun && <div className="field__error">{galat.tahun}</div>}
      {galat.luaran && <div className="field__error">{galat.luaran}</div>}
      <div className="stack stack--sm">
        {luaran.map((l, i) => (
          <div key={i} className="luaran-card">
            <div className="row row--between" style={{ marginBottom: "0.5rem" }}>
              <span className="muted">Luaran {i + 1}</span>
              {luaran.length > 1 && <Button variant="ghost" size="icon" title="Hapus luaran ini" onClick={() => setLuaran(luaran.filter((_, j) => j !== i))}><Icon name="trash" size={14} /></Button>}
            </div>
            <textarea className="input" rows={2} placeholder="Jenis luaran" value={l.jenis_luaran} onChange={(e) => ubahLuaran(i, { jenis_luaran: e.target.value })} style={{ width: "100%", marginBottom: "0.6rem", minHeight: 60, resize: "vertical" }} aria-label={`Jenis luaran ${i + 1}`} />
            <div className="grid-tahun">
              {kolomTahun.map((t) => (
                <Field key={t} label={t}><input value={l.target[t] ?? ""} onChange={(e) => ubahLuaran(i, { target: { ...l.target, [t]: e.target.value } })} aria-label={`Target ${t} luaran ${i + 1}`} /></Field>
              ))}
            </div>
          </div>
        ))}
      </div>
      <div style={{ marginTop: "0.6rem" }}><Button variant="ghost" size="sm" onClick={() => setLuaran([...luaran, { jenis_luaran: "", target: {} }])}><Icon name="plus" size={14} /> Tambah luaran</Button></div>
      {simpan.error && <div style={{ marginTop: "0.8rem" }}><ErrorBox error={simpan.error} /></div>}
    </Modal>
  );
}

/* ------------------------------------------------------------------ impor */
function ImporModal({ onTutup }: { onTutup: () => void }) {
  const [berkas, setBerkas] = useState<File | null>(null);
  const [atomik, setAtomik] = useState(false);
  const unggah = useAksi(() => {
    const f = new FormData();
    f.append("berkas", berkas!);
    return api.upload("/standar-spm/impor", f, { atomik });
  }, { invalidate: INV, diam: true });
  const h = unggah.data;
  return (
    <Modal judul="Impor katalog standar SPM" onTutup={onTutup} lebar footer={<><Button variant="ghost" onClick={onTutup}>Tutup</Button><Button disabled={!berkas || unggah.isPending} onClick={() => unggah.mutate()}>{unggah.isPending && <span className="spinner" />} Impor</Button></>}>
      <Alert jenis="info" judul="Impor hanya menambah">
        Unduh templat, isi, lalu unggah kembali. Butir yang nomornya sudah ada pada standar yang sama <b>dilewati dan tidak diubah</b>; butir lain di katalog tidak disentuh.
        Baris dengan Butir Standar kosong menambah jenis luaran pada butir di atasnya. Berkas rekap standar (satu lembar per kelompok) juga dapat diunggah langsung.
        <div style={{ margin: "0.6rem 0" }}><TombolTemplat path="/standar-spm/impor/templat" namaDasar="templat-impor-standar-spm" /></div>
        Kolom <b>LAM</b> diisi kode LAM bila butir hanya untuk prodi ber-LAM itu; kosong = semua prodi.
      </Alert>
      <div style={{ margin: "1rem 0" }}>
        <Field label="Berkas"><input type="file" accept=".csv,.xlsx" onChange={(e) => { setBerkas(e.target.files?.[0] ?? null); unggah.reset(); }} /></Field>
        <label className="check"><input type="checkbox" checked={atomik} onChange={(e) => setAtomik(e.target.checked)} /> Batalkan semuanya bila ada baris bermasalah</label>
      </div>
      {unggah.error && <ErrorBox error={unggah.error} />}
      {h && (
        <div className="stack">
          <Alert jenis={h.status === "dibatalkan" ? "danger" : h.baris_gagal.length ? "warn" : "ok"} judul={h.status === "dibatalkan" ? "Impor dibatalkan" : `${h.butir_ditambahkan} butir ditambahkan`}>
            {h.status === "dibatalkan"
              ? "Ada baris bermasalah, tidak ada yang disimpan."
              : <>{h.luaran_ditambahkan} jenis luaran{h.standar_baru.length ? `; standar baru: ${h.standar_baru.join(", ")}` : ""}. {h.butir_dilewati.length} butir dilewati karena sudah ada. {h.baris_gagal.length ? `${h.baris_gagal.length} baris bermasalah tidak disimpan.` : ""}
                {h.butir_ditambahkan > 0 && " Standar yang bertambah perlu divalidasi ulang oleh Dekan."}</>}
          </Alert>
          {h.baris_gagal.length > 0 && <div className="table-wrap"><table className="table"><thead><tr><th>Lembar</th><th>Baris</th><th>Kolom</th><th>Masalah</th></tr></thead><tbody>{h.baris_gagal.map((g: Rec, i: number) => <tr key={i}><td>{g.lembar ?? "—"}</td><td>{g.baris}</td><td>{g.kolom}</td><td>{g.pesan}</td></tr>)}</tbody></table></div>}
          {h.butir_dilewati.length > 0 && <details><summary className="muted" style={{ cursor: "pointer" }}>{h.butir_dilewati.length} butir dilewati</summary><div className="table-wrap" style={{ marginTop: "0.5rem" }}><table className="table"><thead><tr><th>Lembar</th><th>Baris</th><th>Butir</th><th>Alasan</th></tr></thead><tbody>{h.butir_dilewati.map((d: Rec, i: number) => <tr key={i}><td>{d.lembar ?? "—"}</td><td>{d.baris}</td><td><span className="butir-code">{d.standar} {d.nomor}</span></td><td>{d.alasan}</td></tr>)}</tbody></table></div></details>}
        </div>
      )}
    </Modal>
  );
}

/* ------------------------------------------------------------------ hapus massal */
function HapusModal({ butir, onTutup, onSelesai }: { butir: Rec[]; onTutup: () => void; onSelesai: () => void }) {
  const hapus = useAksi(() => api.post("/butir-standar/hapus", { ids: butir.map((b) => b.id) }), { invalidate: INV, diam: true, onSuccess: onSelesai });
  const h = hapus.data;
  const contoh = butir.slice(0, 8).map((b) => b.nomor).join(", ");
  return (
    <Modal judul={h ? "Hasil penghapusan" : `Hapus ${butir.length} butir?`} onTutup={onTutup} footer={h ? <Button onClick={onTutup}>Tutup</Button> : <><Button variant="ghost" onClick={onTutup}>Batal</Button><Button variant="danger" disabled={hapus.isPending} onClick={() => hapus.mutate()}>{hapus.isPending && <span className="spinner" />} Hapus {butir.length} butir</Button></>}>
      {!h ? (
        <div className="stack">
          <p>Butir terpilih: <span className="mono">{contoh}{butir.length > 8 ? `, dan ${butir.length - 8} lainnya` : ""}</span>.</p>
          <Alert jenis="warn">Penghapusan tidak dapat dibatalkan, termasuk jenis luaran dan target butir tersebut. Butir yang sudah dipakai pada penetapan PPEPP otomatis dilewati (nonaktifkan saja butir itu). Validasi Dekan pada standar terkait dicabut.</Alert>
        </div>
      ) : (
        <div className="stack">
          <Alert jenis={h.dilewati.length ? "warn" : "ok"} judul={`${h.dihapus} butir dihapus`}>{h.dilewati.length ? `${h.dilewati.length} butir dilewati.` : "Semua butir terpilih terhapus."}</Alert>
          {h.dilewati.length > 0 && <div className="table-wrap"><table className="table"><thead><tr><th>Butir</th><th>Alasan</th></tr></thead><tbody>{h.dilewati.map((d: Rec) => <tr key={d.id}><td><span className="butir-code">{d.nomor ?? "—"}</span></td><td>{d.alasan}</td></tr>)}</tbody></table></div>}
        </div>
      )}
      {hapus.error && <ErrorBox error={hapus.error} />}
    </Modal>
  );
}
