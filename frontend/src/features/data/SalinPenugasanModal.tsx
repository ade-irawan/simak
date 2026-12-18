import { useState } from "react";
import { api } from "@/shared/api/client";
import type { Rec } from "@/shared/api/types";
import { useAksi } from "@/shared/lib/hooks";
import { Alert, Button, ErrorBox, Field, Icon, Modal } from "@/shared/ui";
import type { Opsi } from "./konfigurasi";

const INV = ["/dosen", "/dasbor", "/butir-siklus", "/siklus"];

/**
 * Menyalin penugasan dosen dari satu tahun akademik ke tahun lain. Dosen yang sama tidak diketik ulang dan identitasnya tidak
 * digandakan: yang ditambah hanya baris penugasan (prodi, jenis, proporsi beban) di tahun tujuan. Selalu diperiksa dulu.
 */
export function SalinPenugasanModal({ opsi, fakultas, prodiSendiri, onTutup }: { opsi: Opsi; fakultas: boolean; prodiSendiri?: string; onTutup: () => void }) {
  // opsi.tahun urut terbaru dulu: bawaan = salin dari tahun sebelum yang terbaru ke yang terbaru
  const [ke, setKe] = useState(opsi.tahun[0]?.nilai ?? "");
  const [dari, setDari] = useState(opsi.tahun[1]?.nilai ?? "");
  const [prodi, setProdi] = useState("");
  const [hanyaAktif, setHanyaAktif] = useState(true);
  const badan = (pratinjau: boolean) => ({ dari_tahun_id: dari, ke_tahun_id: ke, prodi_id: fakultas ? prodi || undefined : prodiSendiri, hanya_aktif: hanyaAktif, pratinjau });
  const periksa = useAksi((_: void) => api.post("/dosen/penugasan/salin", badan(true)), { diam: true });
  const salin = useAksi((_: void) => api.post("/dosen/penugasan/salin", badan(false)), {
    invalidate: INV,
    sukses: (r) => `${r.disalin} penugasan disalin ke TA ${r.ke}`,
  });
  const ubah = (set: (v: any) => void) => (v: any) => {
    set(v);
    periksa.reset();
    salin.reset();
  };
  const sama = !!dari && dari === ke;
  const lengkap = !!dari && !!ke && !sama;
  const pr: Rec | undefined = periksa.data;
  const selesai: Rec | undefined = salin.data;
  const hasil = selesai ?? pr;

  return (
    <Modal
      judul="Salin penugasan dosen ke tahun akademik lain"
      onTutup={onTutup}
      lebar
      footer={
        <>
          <Button variant="ghost" onClick={onTutup}>Tutup</Button>
          {!selesai && <Button variant="ghost" disabled={!lengkap || periksa.isPending} onClick={() => periksa.mutate()}>{periksa.isPending && <span className="spinner" />} Periksa dulu</Button>}
          {!selesai && pr && pr.disalin > 0 && (
            <Button disabled={salin.isPending} onClick={() => salin.mutate()}>{salin.isPending && <span className="spinner" />} <Icon name="copy" size={15} /> Salin {pr.disalin} penugasan</Button>
          )}
        </>
      }
    >
      <div className="stack">
        <Alert jenis="info" judul="Tidak perlu mengetik ulang dosen yang sama">
          Dosen dicatat sekali; yang berbeda tiap tahun hanyalah penugasannya. Fitur ini menambahkan penugasan dosen di tahun asal ke tahun tujuan. Penugasan yang sudah ada tidak diubah, data dosen tidak berubah, dan SKS diampu tidak ikut disalin karena berbeda tiap tahun.
        </Alert>
        <div className="form-grid">
          <Field label="Salin dari tahun akademik">
            <select className="input" value={dari} onChange={(e) => ubah(setDari)(e.target.value)}>
              <option value="">Pilih…</option>
              {opsi.tahun.map((t) => <option key={t.nilai} value={t.nilai}>{t.label}</option>)}
            </select>
          </Field>
          <Field label="Ke tahun akademik" galat={sama ? "Tahun asal dan tujuan harus berbeda." : undefined}>
            <select className="input" value={ke} onChange={(e) => ubah(setKe)(e.target.value)}>
              <option value="">Pilih…</option>
              {opsi.tahun.map((t) => <option key={t.nilai} value={t.nilai}>{t.label}</option>)}
            </select>
          </Field>
          {fakultas ? (
            <Field label="Program studi" bantuan="Kosong = semua prodi.">
              <select className="input" value={prodi} onChange={(e) => ubah(setProdi)(e.target.value)}>
                <option value="">Semua prodi</option>
                {opsi.prodi.map((p) => <option key={p.nilai} value={p.nilai}>{p.label}</option>)}
              </select>
            </Field>
          ) : (
            <Field label="Program studi"><div className="muted">Prodi Anda</div></Field>
          )}
          <Field label="Dosen nonaktif">
            <label className="check"><input type="checkbox" checked={hanyaAktif} onChange={(e) => ubah(setHanyaAktif)(e.target.checked)} /> Lewati dosen yang sudah tidak aktif</label>
          </Field>
        </div>
        {periksa.error && <ErrorBox error={periksa.error} />}
        {salin.error && <ErrorBox error={salin.error} />}
        {hasil && (
          <div className="stack">
            <Alert jenis={selesai ? "ok" : hasil.disalin ? "info" : "warn"} judul={selesai ? `${hasil.disalin} penugasan disalin ke TA ${hasil.ke}` : `Akan menyalin ${hasil.disalin} penugasan (${hasil.dosen} dosen) ke TA ${hasil.ke}`}>
              {hasil.disalin === 0 && !selesai ? "Tidak ada yang perlu disalin. " : ""}
              {hasil.sudah_ada > 0 && `${hasil.sudah_ada} penugasan sudah ada di tahun tujuan dan dibiarkan. `}
              {hasil.jumlah_dilewati > 0 && `${hasil.jumlah_dilewati} penugasan dilewati (lihat daftar di bawah).`}
            </Alert>
            {hasil.jumlah_dilewati > 0 && (
              <div className="table-wrap">
                <table className="table">
                  <thead><tr><th>Dosen</th><th>Prodi</th><th>Alasan dilewati</th></tr></thead>
                  <tbody>{hasil.dilewati.map((d: Rec, i: number) => <tr key={i}><td>{d.nama}</td><td>{d.prodi_kode}</td><td>{d.pesan}</td></tr>)}</tbody>
                </table>
                {hasil.jumlah_dilewati > hasil.dilewati.length && <div className="faint" style={{ padding: "0.5rem" }}>…dan {hasil.jumlah_dilewati - hasil.dilewati.length} lainnya.</div>}
              </div>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
