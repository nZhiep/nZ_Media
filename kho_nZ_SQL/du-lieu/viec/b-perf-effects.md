---
ten: nz_effects/nz_image: tang toc KenBurns, CameraShake, ZoomTransition, CrossFade o 1080x1920
trang_thai: xong
uu_tien: 1
nguoi_lam: @nguoi/antigravity
thuoc: @muc_tieu/chang-1-anh-chu
thu_muc: crates/nz_effects
---
Do o 1080x1920 (nzm timeline that, sau khi chu da duoc cache): KenBurns 18 ms, CameraShake 19 ms, ZoomTransition 40 ms, CrossFade 9 ms/khung; render khung ~38 ms con ma hoa ~10 ms chay song song, nen day la diem nghen.

Goi y: sample_bilinear goi f32::round() 4 lan/pixel (khong thanh lenh CPU voi build x86-64 chung) -> dung (v + 0.5) as u8; KenBurns clone ca khung moi lan -> doc tu ban goc, ghi ra khung moi; noi suy so nguyen co dinh (fixed point); tinh toa do sx theo hang. Giu ket qua pixel gan nhu cu (test cu van pass, sai lech <= 1/255).

Dich: moi hieu ung <= 8 ms/khung o 1080x1920. Do bang example bench_effects them kich thuoc 1080x1920 va ghi so truoc/sau vao nhat_ky.

KHONG lam: cache chu trong nz_text (nz_timeline da cache), GPU/NVENC trong nz_videoio_mf (ma hoa khong phai diem nghen, doi quy tac CPU-truoc). Chi tiet: nhat_ky/tra-loi-2-de-xuat-tang-toc-cua-nua-b-*.
