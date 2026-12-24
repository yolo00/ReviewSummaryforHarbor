# Penjadwalan di Vercel

Vercel Schedules menjalankan fungsi Python secara terpisah dari permintaan pengunjung. Jadwal ini memakai fitur beta Vercel Schedules dan SDK Python `vercel-schedules` (Python 3.11 atau lebih baru). Fungsi memeriksa jadwal setiap 15 menit. Pembaruan dimulai setelah tiga hari dari keberhasilan terakhir. Bila suatu tahap gagal, percobaan ulang dilakukan setelah jeda enam jam. Waktu aktual dapat terlambat karena durasi beberapa tahap.

## Persiapan produksi

1. Deploy proyek Flask dengan `app.py`, `vercel.json`, dan `requirements.txt`. Pastikan akses variabel sistem Vercel aktif. Jadwal hanya memproses saat `VERCEL=1` dan `VERCEL_ENV=production`. Menjalankan `python app.py` secara lokal tidak memulai scheduler.
2. Hubungkan PostgreSQL, misalnya Neon melalui Vercel Marketplace, lalu atur `DATABASE_URL` pada lingkungan Production. Gunakan koneksi langsung PostgreSQL yang mengizinkan transaksi. Aplikasi membuat tabel `pbl_scheduler_files` saat eksekusi pertama. Tabel menyimpan salinan status dan berkas hasil agar tetap ada setelah fungsi berhenti. Dashboard membaca hasil tersebut.
3. Sediakan layanan browser Selenium yang dapat dijangkau dari Vercel dan isi `SELENIUM_REMOTE_URL` pada Production dengan alamat WebDriver layanan tersebut. Browser harus mendukung Chrome dan akses ke halaman sumber. Vercel Functions tidak menyediakan browser Selenium bawaan. Pemakaian layanan browser atau database dapat memiliki batas gratis dan biaya tersendiri.
4. Redeploy setelah mengubah variabel. Di dashboard Vercel, periksa Schedules untuk `pembaruan.pembaruan-ulasan` dan riwayat eksekusinya. Jalankan sekali melalui dashboard bila ingin memeriksa hasil tanpa menunggu jadwal berikutnya.

Status awal, CSV mentah, hasil olahan, dan model `data/models/svm_pipeline.pkl` diambil dari berkas proyek saat pertama kali diperlukan. Pastikan berkas tersebut ikut dalam deployment. Waktu lama di `scheduler_state.json` diasumsikan WIB. Model tetap dilatih secara manual dan harus tersedia dalam deployment. Model scikit-learn sebaiknya memakai versi yang sama dengan versi saat model dilatih.

## Batasan

- Pada Hobby, Vercel Schedules mengizinkan jadwal sampai sekali per 15 menit dan membatasi jumlah eksekusi bulanan per tim. Konfigurasi ini memakai pemeriksaan tiap 15 menit, sekitar 2.880–2.976 kali per bulan. Lihat batas terbaru pada dokumentasi Vercel.
- Vercel Functions pada Hobby dibatasi 300 detik per eksekusi dengan Fluid compute. Integrasi memproses target scraping satu per satu. Preprocessing bekerja dalam kelompok 100 baris dan menyimpan checkpoint. Satu eksekusi memakai anggaran sekitar 210 detik. Tahap tunggal yang melampaui anggaran akan gagal dan dicoba lagi setelah enam jam. Riwayat lokal proyek mencatat preprocessing 3.006 ulasan selama 287 detik. Pemrosesan bertahap menghindari batas satu panggilan untuk keseluruhan data, namun waktu tiap kelompok saat diterjemahkan dan waktu scraping nyata tetap perlu dipantau di log Vercel.
- Pemrosesan dan orkestrasi berjalan di Vercel, sementara browser berjalan di layanan Selenium yang dikonfigurasi. Tidak diperlukan perangkat pengunjung. Ketersediaan sumber dan layanan browser tetap memengaruhi keberhasilan scraping.
- Tombol proses manual yang memakai thread lokal mengembalikan pesan bahwa mode tersebut tidak tersedia di produksi Vercel. Perintah lokal yang sudah ada pada `modules.scheduler` tetap dapat dipakai di komputer sendiri.

Referensi

- https://vercel.com/docs/schedules/configuration
- https://vercel.com/docs/schedules/sdk/python
- https://vercel.com/docs/schedules/limits
- https://vercel.com/docs/functions/configuring-functions/duration
- https://vercel.com/docs/postgres
