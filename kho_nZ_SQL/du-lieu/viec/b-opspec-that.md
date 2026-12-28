---
ten: Dang ky OpSpec that cho crop/color/caption_karaoke (+ resize, fit_canvas, vignette, blur, ken_burns, camera_shake) trong nz_recipe::Registry
trang_thai: xong
uu_tien: 3
nguoi_lam: @nguoi/antigravity
thuoc: @muc_tieu/chang-3-video
thu_muc: crates/nz_recipe (chi them OpSpec; xin Claude neu can doi ham khac)
---
Hien timeline co bo hieu ung rieng trong nz_timeline/src/spec.rs (color, vignette, blur, ken_burns, camera_shake, fade). Cac op image trong nz_recipe van la Planned va thieu tham so that (crop thieu focus; color.preset nen la Choice comic_vibrant|cinematic_warm|cinematic_cool|noir|vivid_pop; caption_karaoke thieu size_px/stroke/shadow/backdrop/anchor). Dang ky de `nzm ops` va JSON Schema noi dung that. Uu tien thap: lam sau b-perf-effects; neu muon dung chung ten/tham so voi timeline thi doc nz_timeline/src/spec.rs truoc de khong lech.
