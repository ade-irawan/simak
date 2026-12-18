import { useState } from "react";
import type { Rec } from "@/shared/api/types";
import { useApi } from "@/shared/lib/hooks";
import { Button, Card, Icon, KartuAngka, KartuGrafik, Loading, ErrorBox, type DataGrafik } from "@/shared/ui";

const KUNCI = "simak.grafik.terbuka";

function bacaTerbuka(): boolean {
  try {
    return localStorage.getItem(KUNCI) !== "tidak";
  } catch {
    return true;
  }
}

/** Grafik pemantauan satu sumber data inti, mengikuti cakupan prodi pemakai (Kaprodi: prodinya; Dekan: semua atau satu prodi).
 *  `tahunId` hanya dipakai sumber yang keanggotaannya per tahun (dosen): komposisi dosen yang bertugas pada tahun itu. */
export function PanelGrafik({ sumber, prodiId, tahunId = "" }: { sumber: string; prodiId: string; tahunId?: string }) {
  const [terbuka, setTerbuka] = useState(bacaTerbuka);
  const q = useApi<Rec>(terbuka ? `/${sumber}/ringkasan` : null, { prodi_id: prodiId, tahun_akademik_id: tahunId });
  const ganti = () => {
    setTerbuka(!terbuka);
    try {
      localStorage.setItem(KUNCI, terbuka ? "tidak" : "ya");
    } catch {
      /* penyimpanan peramban tidak tersedia: pilihan hanya berlaku di halaman ini */
    }
  };
  const cakupan = q.data?.prodi?.length ? (q.data.prodi.length > 3 ? `${q.data.prodi.length} program studi` : q.data.prodi.map((p: Rec) => p.nama).join(", ")) : "";
  return (
    <section className="stack" aria-label="Grafik pemantauan">
      <div className="row row--between">
        <div>
          <strong>Grafik pemantauan</strong>
          {cakupan && <span className="muted"> · {cakupan}</span>}
        </div>
        <Button variant="ghost" size="sm" onClick={ganti} aria-expanded={terbuka}>
          <Icon name={terbuka ? "chevronUp" : "chevronDown"} size={14} /> {terbuka ? "Sembunyikan" : "Tampilkan grafik"}
        </Button>
      </div>
      {terbuka && (
        q.isLoading ? <Card><Loading teks="Menyusun grafik…" /></Card>
        : q.error ? <ErrorBox error={q.error} />
        : q.data && (
          <>
            {q.data.kartu.length > 0 && <div className="grid grid--kartu-angka">{q.data.kartu.map((k: Rec) => <KartuAngka key={k.label} k={k as never} />)}</div>}
            <div className="grid grid--grafik">{q.data.grafik.map((g: DataGrafik) => <KartuGrafik key={g.id} g={g} />)}</div>
          </>
        )
      )}
    </section>
  );
}
